package arcon.phone;

import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;
import android.webkit.WebView;

import java.io.File;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Random;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Tests over USB, without a sound and without the microphone:
 *   adb shell am instrument -w -e what name arcon.phone/.Check       computer voices say its name into a file, and the wake word hears the file
 *   adb shell am instrument -w -e what sound arcon.phone/.Check      the volume goes up and down, and back to what it was
 *   adb shell "am instrument -w --no-restart -e what do -e order '{\"what\":\"state\"}' arcon.phone/.Check"    carries out an order as if it came from home
 *   adb shell am instrument -w -e what page -e secs 300 arcon.phone/.Check    the page with a chat of its own, which can be looked at from the PC
 */
public final class Check extends Instrumentation {
    private Bundle args;

    @Override public void onCreate(Bundle b) { super.onCreate(b); args = b; start(); }

    @Override public void onStart() {
        super.onStart();
        Bundle out = new Bundle();
        try {
            String what = args.getString("what", "");
            out.putString(REPORT_KEY_STREAMRESULT, "\n" + (what.equals("name") ? name() : what.equals("do") ? Does.order(new org.json.JSONObject(args.getString("order"))).toString() : what.equals("page") ? page() : what.equals("sound") ? sound() : "Nothing to do") + "\n");
        } catch (Exception e) { out.putString(REPORT_KEY_STREAMRESULT, "\nFAILED " + android.util.Log.getStackTraceString(e)); }
        finish(0, out);
    }

    private String page() throws InterruptedException {
        runOnMainSync(() -> { WebView.setWebContentsDebuggingEnabled(true); Page.test = true; });
        getTargetContext().startActivity(new Intent(getTargetContext(), Backdrop.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        Thread.sleep(800);
        getTargetContext().startActivity(Hud.intent(getTargetContext(), "page"));
        long end = System.currentTimeMillis() + 1000L * Integer.parseInt(args.getString("secs", "60"));
        File stop = new File(getTargetContext().getCacheDir(), "stop");
        while (System.currentTimeMillis() < end && !stop.exists()) Thread.sleep(500);
        stop.delete();
        return "The page was open. Touches that reached what is behind it: " + Backdrop.touches;
    }

    private String sound() throws Exception {
        android.media.AudioManager a = getTargetContext().getSystemService(android.media.AudioManager.class);
        int music = android.media.AudioManager.STREAM_MUSIC, was = a.getStreamVolume(music);
        boolean muted = a.isStreamMute(music);
        StringBuilder all = new StringBuilder("steps: " + a.getStreamMaxVolume(music) + ", music on this phone: " + a.isMusicActive() + "\n");
        try {
            for (String o : new String[] {"{do:level}", "{do:volume,level:40}", "{do:step,by:10}", "{do:step,by:-5}", "{do:mute}", "{do:level}", "{do:step,by:10}", "{do:mute}", "{do:unmute}", "{do:volume,level:0}", "{do:unmute}",
                "{do:volume,level:1}", "{do:step,by:-25}", "{do:volume,level:250}", "{do:step,by:10}", "{do:dance}"})
                all.append(o).append(" -> ").append(Reach.carryOut(new org.json.JSONObject(o).put("what", "sound"))).append('\n');
            all.append("unknown -> ").append(Reach.carryOut(new org.json.JSONObject("{what:door}"))).append('\n');
        } finally {
            a.adjustStreamVolume(music, muted ? android.media.AudioManager.ADJUST_MUTE : android.media.AudioManager.ADJUST_UNMUTE, 0);
            if (!muted) a.setStreamVolume(music, was, 0);
        }
        return all + "back to " + a.getStreamVolume(music) + ", it was " + was;
    }

    // -- the wake word ---------------------------------------------------------------------------------------

    private void say(String text) { Bundle b = new Bundle(); b.putString(REPORT_KEY_STREAMRESULT, text + "\n"); sendStatus(0, b); }

    private String name() throws Exception {
        String[] calls = {"Hey ARCON", "Hey ARCON, what's the weather tomorrow?", "Hey Arkon, turn the volume down.", "hey archon set a timer for ten minutes", "Hey Orcon", "Hey Orkon, open Spotify.", "hey orkin", "Hey Or Con"};
        String[] others = {"Hey Aaron, are you coming tonight?", "Okay, our contract ends in March.", "Hey, are you gone already?", "I read an article about the archaeology of Oregon.",
            "They are coming home on Sunday.", "Hey Siri, what time is it?", "Hey Google, play some music.", "Hey, our conference call starts at nine.", "Turn on the air conditioner, please.",
            "He argued on and on about the weather.", "The Marconi radio stood in the hall.", "Hey Marcus, how are you doing today?", "Okay ARCON, open the browser on the laptop.", "Okay Orcon, what's the time?", "He organized the whole trip himself.", "They organise a party every year.",
            "Hey Morgan, did you eat?", "Hey, our corn is ready."};
        CountDownLatch up = new CountDownLatch(1);
        TextToSpeech tts = new TextToSpeech(getTargetContext(), s -> up.countDown(), "com.google.android.tts");
        up.await(15, TimeUnit.SECONDS);
        List<Voice> voices = new ArrayList<>();
        int per = Integer.parseInt(args.getString("voices", "3"));
        for (String country : new String[] {"IN", "US", "GB"}) {
            int n = 0;
            for (Voice v : tts.getVoices()) {
                if (!v.getLocale().getLanguage().equals("en") || !v.getLocale().getCountry().equals(country) || v.isNetworkConnectionRequired() || v.getFeatures().contains("notInstalled") || v.getName().endsWith("-language")) continue;
                if (n++ < per) voices.add(v);
            }
        }
        say(voices.size() + " computer voices");
        Name name = new Name(Name.folder());
        int[] good = new int[calls.length];
        int wrong = 0, said = 0;
        long took = 0, length = 0;
        StringBuilder more = new StringBuilder();
        for (Voice v : voices) {
            for (int i = 0; i < calls.length + others.length; i++) {
                String text = i < calls.length ? calls[i] : others[i - calls.length];
                short[] sound = speak(tts, v, text);
                if (sound != null && args.containsKey("db")) sound = inTheRoom(sound, Double.parseDouble(args.getString("db")));
                if (sound != null && args.containsKey("keep")) keep(sound, v.getName() + "-" + i);
                if (sound == null) { more.append("no sound: ").append(v.getName()).append('\n'); break; }
                long t = System.nanoTime();
                int heard = -1;
                for (int at = 0; at + Name.STEP <= sound.length; at += Name.STEP) {
                    short[] step = java.util.Arrays.copyOfRange(sound, at, at + Name.STEP);
                    if (name.hear(step, step.length) && heard < 0) heard = at + Name.STEP;
                }
                for (int at = 0; at < 10; at++) { // the room goes on after the last word
                    short[] step = args.containsKey("db") ? java.util.Arrays.copyOfRange(sound, (at + 2) * Name.STEP, (at + 3) * Name.STEP) : new short[Name.STEP];
                    if (name.hear(step, step.length) && heard < 0) heard = sound.length;
                }
                took += System.nanoTime() - t;
                length += sound.length;
                if (i < calls.length) { if (heard >= 0) good[i]++; else more.append("missed: ").append(v.getName()).append(": ").append(text).append('\n'); }
                else { said++; if (heard >= 0) { wrong++; more.append("woke wrongly: ").append(v.getName()).append(": ").append(text).append('\n'); } }
            }
        }
        for (int i = 0; i < calls.length; i++) more.append(good[i]).append(" of ").append(voices.size()).append("  ").append(calls[i]).append('\n');
        more.append(String.format(Locale.ROOT, "Woke wrongly %d of %d. Work: %.1f%% of one processor while someone talks.%n", wrong, said, 100.0 * took / 1e9 / (length / (double) Name.RATE)));
        // a quiet room with a little noise
        Random r = new Random(1);
        int before = name.worked, steps = name.steps;
        for (int i = 0; i < 600; i++) { short[] q = new short[Name.STEP]; for (int j = 0; j < q.length; j++) q[j] = (short) (r.nextGaussian() * 25); name.hear(q, q.length); }
        more.append("In a quiet minute it listens closely ").append((name.worked - before) * 100 / (name.steps - steps)).append("% of the time.\n");
        name.close();
        tts.shutdown();
        return more.toString();
    }

    /** As loud as a voice arrives at the phone, with the noise of a room: -e db -46 */
    private static short[] inTheRoom(short[] sound, double db) {
        double most = 0;
        double[] steps = new double[sound.length / Name.STEP];
        for (int i = 0; i < steps.length; i++) { for (int j = 0; j < Name.STEP; j++) steps[i] += Math.pow(sound[i * Name.STEP + j], 2); steps[i] = Math.sqrt(steps[i] / Name.STEP); most = Math.max(most, steps[i]); }
        double sum = 0; int n = 0;
        for (double s : steps) if (s > most * 0.2) { sum += s * s; n++; }
        double by = 32768 * Math.pow(10, db / 20) / Math.sqrt(sum / Math.max(1, n));
        Random r = new Random(2);
        short[] out = new short[sound.length + 2 * Name.RATE];
        double low = 0, room = 32768 * Math.pow(10, -53.5 / 20);
        for (int i = 0; i < out.length; i++) { // a fan: mostly low
            low = 0.93 * low + r.nextGaussian();
            double voice = i >= 2 * Name.RATE ? sound[i - 2 * Name.RATE] * by : 0;
            out[i] = (short) Math.max(-32768, Math.min(32767, voice + low * room * Math.sqrt(1 - 0.93 * 0.93)));
        }
        return out;
    }

    /** Raw sound (16 bit, 16000 a second) into the test folder: -e keep 1 */
    private void keep(short[] sound, String as) throws Exception {
        File folder = new File(getTargetContext().getExternalFilesDir(null), "say");
        folder.mkdirs();
        ByteBuffer b = ByteBuffer.allocate(sound.length * 2).order(ByteOrder.LITTLE_ENDIAN);
        b.asShortBuffer().put(sound);
        Files.write(new File(folder, as + ".raw").toPath(), b.array());
    }

    /** What a computer voice says, with a second of quiet noise before and after, as the microphone would give it. */
    private short[] speak(TextToSpeech tts, Voice v, String text) throws Exception {
        File f = new File(getTargetContext().getCacheDir(), "say.wav");
        f.delete();
        CountDownLatch done = new CountDownLatch(1);
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override public void onStart(String id) { }
            @Override public void onDone(String id) { done.countDown(); }
            @Override public void onError(String id) { done.countDown(); }
        });
        tts.setVoice(v);
        if (tts.synthesizeToFile(text, new Bundle(), f, "x") != TextToSpeech.SUCCESS || !done.await(20, TimeUnit.SECONDS) || f.length() < 1000) return null;
        ByteBuffer b = ByteBuffer.wrap(Files.readAllBytes(f.toPath())).order(ByteOrder.LITTLE_ENDIAN);
        f.delete();
        int rate = b.getInt(24), from = 44, n = (b.capacity() - from) / 2;
        int out = (int) ((long) n * Name.RATE / rate);
        short[] s = new short[out + 2 * Name.RATE];
        Random r = new Random(7);
        for (int i = 0; i < s.length; i++) s[i] = (short) (r.nextGaussian() * 20);
        for (int i = 0; i < out; i++) {
            double x = (double) i * rate / Name.RATE;
            int j = Math.min((int) x, n - 2);
            double y = b.getShort(from + 2 * j) * (1 - x + j) + b.getShort(from + 2 * j + 2) * (x - j);
            s[Name.RATE + i] += (short) (y * 0.35); // from across a table
        }
        return s;
    }
}
