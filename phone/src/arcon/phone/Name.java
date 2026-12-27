package arcon.phone;

import com.k2fsa.sherpa.onnx.FeatureConfig;
import com.k2fsa.sherpa.onnx.KeywordSpotter;
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig;
import com.k2fsa.sherpa.onnx.OnlineModelConfig;
import com.k2fsa.sherpa.onnx.OnlineStream;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.LinkedHashSet;
import java.util.Set;

/** Hears "Hey ARCON", on the phone itself. While it is quiet, it only measures how loud it is. */
final class Name {
    static final int RATE = 16000, STEP = 1600;
    private final KeywordSpotter spotter;
    private final OnlineStream stream;
    private final float[][] before = new float[8][]; // what came just before, for when it stops being quiet
    private final double[] levels = new double[15]; // how loud it was in the last 1.5 seconds
    private float gain = 1;
    private float[] held; // the newest step, which waits for the next one
    String how = ""; // how loud the last call was: numbers for the log
    private int at;
    private double floor = -1; // how loud the room is, without the hum
    private int awake;
    int steps, worked; // for the tests: how often it had to listen closely

    /** How this user says it, learned in Teach.java: one spelling in each line. */
    static File mine() { return new File(App.app.getFilesDir(), "mine.txt"); }

    /**
     * The folder with the model and all spellings, or null if the ones in the app are enough. Others can be put on the
     * phone over USB for tests (Android/data/arcon.phone/files/kws/keywords.txt).
     */
    static File folder() {
        File words = new File(App.app.getExternalFilesDir(null), "kws/keywords.txt"), to = new File(App.app.getFilesDir(), "kws");
        if (!words.exists() && !mine().exists()) return null;
        to.mkdirs();
        try {
            for (String f : new String[] {"encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt"})
                try (InputStream in = App.app.getAssets().open("kws/" + f)) { Files.copy(in, new File(to, f).toPath(), StandardCopyOption.REPLACE_EXISTING); }
            Set<String> all = new LinkedHashSet<>();
            if (mine().exists()) for (String s : Files.readAllLines(mine().toPath())) if (!s.isBlank()) all.add(s.trim() + " :2.0 #0.15 @HEY_ARCON");
            try (BufferedReader in = new BufferedReader(new InputStreamReader(words.exists() ? new FileInputStream(words) : App.app.getAssets().open("kws/keywords.txt"), StandardCharsets.UTF_8))) {
                for (String s; (s = in.readLine()) != null; ) {
                    String spelled = s.split(" :")[0].trim() + " :";
                    if (!s.isBlank() && all.stream().noneMatch(a -> a.startsWith(spelled))) all.add(s);
                }
            }
            Files.write(new File(to, "keywords.txt").toPath(), all);
            return to;
        } catch (IOException e) { return null; }
    }

    static OnlineModelConfig model(String in) {
        OnlineModelConfig model = new OnlineModelConfig();
        model.getTransducer().setEncoder(in + "encoder.onnx");
        model.getTransducer().setDecoder(in + "decoder.onnx");
        model.getTransducer().setJoiner(in + "joiner.onnx");
        model.setTokens(in + "tokens.txt");
        model.setModelType("zipformer2");
        model.setNumThreads(1);
        return model;
    }

    static float[] floats(short[] sound, int n) {
        float[] f = new float[n];
        for (int i = 0; i < n; i++) f[i] = sound[i] / 32768f;
        return f;
    }

    /** folder: where the model is, or null for the one in the app. */
    Name(File folder) {
        String in = folder == null ? "kws/" : folder.getPath() + "/";
        KeywordSpotterConfig c = new KeywordSpotterConfig();
        c.setFeatConfig(new FeatureConfig(RATE, 80, 0f));
        c.setModelConfig(model(in));
        c.setKeywordsFile(in + "keywords.txt");
        c.setMaxActivePaths(12); // with 4 the right spelling was often thrown out too early: 27 of 48 calls instead of 38
        c.setNumTrailingBlanks(3); // "he organized" goes on where "hey Orcon" ends
        spotter = new KeywordSpotter(folder == null ? App.app.getAssets() : null, c);
        stream = spotter.createStream("");
    }

    /** Whether it wakes up to this sound. */
    boolean wakes(short[] sound) {
        boolean called = false;
        short[] step = new short[STEP];
        for (int at = 0; at < sound.length + 10 * STEP; at += STEP) {
            java.util.Arrays.fill(step, (short) 0);
            if (at < sound.length) System.arraycopy(sound, at, step, 0, Math.min(STEP, sound.length - at));
            called |= hear(step, STEP);
        }
        return called;
    }

    /**
     * The next tenth of a second. True if its name was just said.
     *
     * A normal voice an arm's length away is only 8 to 12 dB louder than a room with a fan, a soft one 4. So the hum is left
     * out when it measures how loud it is, and the model gets everything about as loud as a voice close by. It stays one step
     * behind, so that the first word is not made far too loud. Measured on the phone's own processor with the noise of the
     * user's room (27 December 2026), 48 calls: soft 22, normal 38, louder 32; before it was 7, 14 and 24.
     */
    boolean hear(short[] sound, int n) {
        float[] f = held;
        held = floats(sound, n);
        return f != null && hear(f, held);
    }

    private boolean hear(float[] f, float[] next) {
        int n = f.length;
        double sum = 0, rough = 0, coming = 0;
        for (int i = 0; i < n; i++) { sum += f[i] * f[i]; if (i > 0) rough += (f[i] - f[i - 1]) * (f[i] - f[i - 1]); }
        for (float s : next) coming += s * s;
        if (sum == 0 && awake <= 0) return false; // the microphone is just starting, or Android gives it nothing
        double loud = 32768 * Math.sqrt(rough / Math.max(1, n - 1));
        if (sum > 0) floor = floor < 0 ? loud : floor + (loud - floor) * (loud < floor ? 0.3 : awake <= 0 ? 0.02 : 0.01);
        levels[steps++ % levels.length] = Math.sqrt(sum / n);
        boolean speech = loud > Math.max(6, floor * 1.3);
        if (!speech && awake <= 0) { before[at++ % before.length] = f; return false; }
        double peak = Math.max(1e-4, Math.sqrt(coming / Math.max(1, next.length)));
        for (double l : levels) peak = Math.max(peak, l);
        float want = (float) Math.min(30, 0.06 / peak);
        if (awake <= 0) {
            gain = want;
            for (int i = 0; i < before.length; i++) { float[] b = before[(at + i) % before.length]; if (b != null) give(b, want); }
            java.util.Arrays.fill(before, null);
        }
        awake = speech ? 15 : awake - 1;
        worked++;
        give(f, want);
        boolean called = false;
        while (spotter.isReady(stream)) {
            spotter.decode(stream);
            String word = spotter.getResult(stream).getKeyword();
            if (word.isEmpty()) continue;
            called |= !word.startsWith("OKAY"); // "Okay ARCON" is for the PC
            spotter.reset(stream);
        }
        if (called) how = String.format(java.util.Locale.ROOT, "voice %.0f dB, room %.0f", 20 * Math.log10(peak), 20 * Math.log10(floor / 32768));
        return called;
    }

    /** How loud it is, 0 to 1. */
    static double loud(short[] sound, int n) {
        double sum = 0;
        for (int i = 0; i < n; i++) sum += (double) sound[i] * sound[i];
        return Math.sqrt(sum / Math.max(1, n)) / 32768;
    }

    /** The whole sound, as loud as a voice close by. */
    static float[] louder(short[] sound) {
        double most = 1e-4;
        for (int i = 0; i + STEP <= sound.length; i += STEP) most = Math.max(most, loud(java.util.Arrays.copyOfRange(sound, i, i + STEP), STEP));
        float[] f = floats(sound, sound.length);
        float gain = (float) Math.min(30, 0.06 / most);
        for (int i = 0; i < f.length; i++) f[i] = Math.max(-1, Math.min(1, f[i] * gain));
        return f;
    }

    static double decibel(double loud) { return 20 * Math.log10(Math.max(loud, 1e-6)); }

    /** To the model, made louder: from the gain so far to the new one. */
    private void give(float[] f, float want) {
        float[] g = new float[f.length];
        for (int i = 0; i < f.length; i++) g[i] = Math.max(-1, Math.min(1, f[i] * (gain + (want - gain) * i / f.length)));
        gain = want;
        stream.acceptWaveform(g, RATE);
    }

    void close() { stream.release(); spotter.release(); }
}
