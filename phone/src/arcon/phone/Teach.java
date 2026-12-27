package arcon.phone;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import com.k2fsa.sherpa.onnx.FeatureConfig;
import com.k2fsa.sherpa.onnx.OnlineModelConfig;
import com.k2fsa.sherpa.onnx.OnlineRecognizer;
import com.k2fsa.sherpa.onnx.OnlineRecognizerConfig;
import com.k2fsa.sherpa.onnx.OnlineStream;

import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * Learns how the user says "Hey ARCON". The model writes every voice a little differently ("hey or gan", "he harkon"). The
 * user says it a few times, and what the model wrote is added to the spellings in Name.java. The sound is only kept in
 * memory until this is over. Only the spellings are saved, on the phone.
 */
final class Teach implements Runnable {
    static final int TIMES = 6;
    private static final int GIVE_UP = 45000;
    private static volatile Teach now;

    static void start() { stop(); now = new Teach(); new Thread(now, "teach").start(); }
    static void stop() { now = null; }

    @SuppressLint("MissingPermission")
    @Override public void run() {
        AudioRecord mic = null;
        List<short[]> calls = new ArrayList<>();
        try {
            Ears.letGo();
            Thread.sleep(400); // until it has let go of the microphone
            mic = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, Name.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, 2 * Name.RATE);
            if (mic.getState() != AudioRecord.STATE_INITIALIZED) { end("mic", 0, 0, 0); return; }
            mic.startRecording();
            post("say", 0, 0, 0);
            Cut cut = new Cut();
            short[] sound = new short[Name.STEP];
            long until = System.currentTimeMillis() + GIVE_UP;
            while (now == this && calls.size() < TIMES && System.currentTimeMillis() < until) {
                int n = mic.read(sound, 0, sound.length);
                if (n <= 0) { end("mic", 0, 0, 0); return; }
                short[] call = cut.hear(sound, n);
                if (call == null) continue;
                calls.add(call);
                post("say", calls.size(), 0, 0);
            }
            mic.release();
            mic = null;
            if (now != this) return;
            if (calls.size() < 3) { end("few", calls.size(), 0, 0); return; }
            int before = heard(calls);
            Set<String> mine = new LinkedHashSet<>();
            for (String s : write(calls)) if (fits(s)) mine.add(s);
            File kept = Name.mine();
            byte[] old = kept.exists() ? Files.readAllBytes(kept.toPath()) : null;
            Files.write(kept.toPath(), mine);
            int after = heard(calls);
            if (after < before) { if (old == null) kept.delete(); else Files.write(kept.toPath(), old); after = before; }
            Log.i("ARCON", "Learned its name: heard " + before + " of " + calls.size() + " before, " + after + " now");
            end("done", calls.size(), before, after);
        } catch (InterruptedException | IOException | RuntimeException e) {
            Log.w("ARCON", "Could not learn its name: " + e);
            end("failed", 0, 0, 0);
        } finally {
            if (mic != null) mic.release();
            if (now == this || now == null) Ears.free();
            Ears.again();
        }
    }

    /** Tells the page how it goes: n calls so far; at the end, how many of them it heard before and hears now. */
    private void post(String how, int n, int before, int after) {
        if (now == this) new Handler(Looper.getMainLooper()).post(() -> Page.of(App.app).js("arcon.learned('" + how + "'," + n + "," + before + "," + after + ")"));
    }
    private void end(String how, int n, int before, int after) { post(how, n, before, after); }

    /** How many of these the phone wakes up to. */
    static int heard(List<short[]> calls) {
        Name name = new Name(Name.folder());
        int good = 0;
        for (short[] c : calls) if (name.wakes(c)) good++;
        name.close();
        return good;
    }

    /** What the model writes for each of these: its own pieces of words, with spaces between them. */
    static List<String> write(List<short[]> calls) {
        OnlineModelConfig model = Name.model("kws/");
        OnlineRecognizerConfig c = new OnlineRecognizerConfig();
        c.setFeatConfig(new FeatureConfig(Name.RATE, 80, 0f));
        c.setModelConfig(model);
        c.setEnableEndpoint(false);
        c.setDecodingMethod("greedy_search");
        OnlineRecognizer all = new OnlineRecognizer(App.app.getAssets(), c);
        List<String> written = new ArrayList<>();
        for (short[] call : calls) {
            OnlineStream s = all.createStream("");
            s.acceptWaveform(new float[Name.RATE / 5], Name.RATE);
            s.acceptWaveform(Name.louder(call), Name.RATE);
            s.acceptWaveform(new float[Name.RATE * 6 / 10], Name.RATE);
            s.inputFinished();
            while (all.isReady(s)) all.decode(s);
            written.add(String.join(" ", all.getResult(s).getTokens()));
            s.release();
        }
        all.release();
        return written;
    }

    /** Whether that can be the name: not a cough, not a whole sentence, not what is said to the PC. */
    static boolean fits(String written) {
        String[] parts = written.trim().split(" +");
        int letters = written.replaceAll("[^A-Z]", "").length();
        return parts.length >= 3 && parts.length <= 9 && letters >= 6 && letters <= 14 && !parts[0].startsWith("\u2581OK") && !written.startsWith("\u2581O K");
    }

    /** Cuts what the microphone hears into single calls. */
    static final class Cut {
        private final short[][] before = new short[4][];
        private short[] call = new short[3 * Name.RATE];
        private int at, length, loudSteps, quiet;
        private double floor = -1, hum = -1; // how loud the room is, without its hum and with it

        /** The next tenth of a second. A call, once it is over. */
        short[] hear(short[] sound, int n) {
            double sum = 0;
            for (int i = 1; i < n; i++) sum += Math.pow(sound[i] - sound[i - 1], 2);
            double loud = Math.sqrt(sum / Math.max(1, n - 1)), all = 32768 * Name.loud(sound, n); // "Orcon" is nearly all low sound
            if (loud == 0) return null; // the microphone is just starting
            floor = floor < 0 ? loud : floor + (loud - floor) * (loud < floor ? 0.3 : 0.01);
            hum = hum < 0 ? all : hum + (all - hum) * (all < hum ? 0.3 : 0.01);
            boolean speech = loud > Math.max(10, floor * 1.6) || all > Math.max(30, hum * 1.8);
            short[] s = java.util.Arrays.copyOf(sound, n);
            if (length == 0 && !speech) { before[at++ % before.length] = s; return null; }
            if (length == 0) for (int i = 0; i < before.length; i++) { short[] b = before[(at + i) % before.length]; if (b != null) add(b); }
            add(s);
            if (speech) { loudSteps++; quiet = 0; } else quiet++;
            if (quiet < 6 && length < call.length - Name.STEP) return null;
            short[] whole = java.util.Arrays.copyOf(call, length);
            boolean good = loudSteps >= 4 && quiet >= 6; // too short is a cough, too long is talk
            length = loudSteps = quiet = 0;
            java.util.Arrays.fill(before, null);
            return good ? whole : null;
        }

        private void add(short[] s) { int m = Math.min(s.length, call.length - length); System.arraycopy(s, 0, call, length, m); length += m; }
    }
}
