package arcon.phone;

import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * How ARCON gets something done on this phone. The phone asks home "is there anything for me?", and home answers when there is, or after some
 * minutes with nothing. So nothing on the phone can be reached from outside, and waiting costs next to no battery.
 * It runs as long as Ears does. Does.java carries the orders out; the volume is here.
 */
final class Reach implements Runnable {
    private static Reach now;
    private static ConnectivityManager.NetworkCallback network;

    private final String home;
    private volatile boolean on = true;
    private volatile HttpURLConnection line;
    private String last = ""; // the newest order, which can come twice if the line broke before home heard the answer
    private JSONObject lastAnswer;

    private Reach(String home) { this.home = home; }

    static synchronized void start() {
        if (now != null) { now.hurry(); return; }
        now = new Reach("https://" + App.app.getString(R.string.home));
        new Thread(now, "reach").start();
        network = new ConnectivityManager.NetworkCallback() {
            @Override public void onAvailable(Network n) { synchronized (Reach.class) { if (now != null) now.hurry(); } }
        };
        App.app.getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(network);
    }

    static synchronized void stop() {
        if (now == null) return;
        App.app.getSystemService(ConnectivityManager.class).unregisterNetworkCallback(network);
        Reach r = now;
        now = null;
        r.on = false;
        r.hurry();
        new Thread(() -> { HttpURLConnection c = r.line; if (c != null) c.disconnect(); }).start(); // not on the main thread
    }

    private synchronized void hurry() { notifyAll(); }
    private synchronized void rest(long ms) throws InterruptedException { if (on) wait(ms); }

    @Override public void run() {
        int failed = 0;
        try {
            while (on) {
                try {
                    JSONObject order = ask("next", null);
                    failed = 0;
                    if (order.has("rest")) { rest(order.getLong("rest") * 1000); continue; }
                    String id = order.optString("id");
                    if (id.isEmpty()) continue;
                    if (!id.equals(last)) { lastAnswer = carryOut(order).put("id", id); last = id; }
                    ask("done", lastAnswer);
                } catch (IOException | JSONException | RuntimeException e) {
                    if (!on) break;
                    if (failed == 0) Log.i("ARCON", "Home cannot be reached for orders: " + e);
                    rest(Math.min(300_000L, 2000L << Math.min(failed++, 8))); // a new network ends the waiting
                }
            }
        } catch (InterruptedException e) {
            // the end
        }
    }

    private JSONObject ask(String what, JSONObject send) throws IOException, JSONException {
        HttpURLConnection c = (HttpURLConnection) new URL(home + "/api/phone/" + what).openConnection();
        line = c;
        try {
            c.setConnectTimeout(10_000);
            c.setReadTimeout(send == null ? 600_000 : 10_000); // home answers after nine minutes at the latest
            c.setRequestProperty("x-arcon", "1");
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("content-type", "application/json");
            try (OutputStream out = c.getOutputStream()) { out.write((send == null ? "{}" : send.toString()).getBytes(StandardCharsets.UTF_8)); }
            if (c.getResponseCode() != 200) throw new IOException("home says " + c.getResponseCode());
            try (InputStream in = c.getInputStream()) { return new JSONObject(new String(in.readAllBytes(), StandardCharsets.UTF_8)); }
        } finally {
            line = null;
            c.disconnect();
        }
    }

    // -- orders --------------------------------------------------------------------------------------------

    static JSONObject carryOut(JSONObject order) throws JSONException {
        try {
            return "sound".equals(order.optString("what")) ? sound(order) : Does.order(order);
        } catch (RuntimeException e) { return new JSONObject().put("error", String.valueOf(e.getMessage())); }
    }

    /** The volume of music, videos and ARCON's voice. Levels are in percent; many phones have only 15 steps, this one has 150. */
    private static JSONObject sound(JSONObject o) throws JSONException {
        AudioManager a = App.app.getSystemService(AudioManager.class);
        final int music = AudioManager.STREAM_MUSIC, show = AudioManager.FLAG_SHOW_UI;
        int most = a.getStreamMaxVolume(music), was = a.getStreamVolume(music), to = was;
        boolean muted = a.isStreamMute(music);
        switch (o.optString("do")) {
            case "volume": {
                int level = Math.max(0, Math.min(100, o.getInt("level")));
                to = level == 0 ? 0 : Math.max(1, Math.round(level * most / 100f));
                break;
            }
            case "step": {
                int by = o.getInt("by"), steps = Math.max(1, Math.round(Math.abs(by) * most / 100f)); // at least one step, or nothing would change
                to = Math.max(0, Math.min(most, by > 0 ? was + steps : was - steps));
                break;
            }
            case "mute": a.adjustStreamVolume(music, AudioManager.ADJUST_MUTE, show); break;
            case "unmute":
                a.adjustStreamVolume(music, AudioManager.ADJUST_UNMUTE, show);
                if (a.getStreamVolume(music) == 0) a.setStreamVolume(music, Math.max(1, Math.round(most * 0.3f)), show);
                break;
            default: // only look
        }
        if (to != was) {
            if (muted && to > 0) a.adjustStreamVolume(music, AudioManager.ADJUST_UNMUTE, 0);
            a.setStreamVolume(music, to, show);
            if (a.getMode() == AudioManager.MODE_IN_COMMUNICATION) { // then ARCON's voice has the volume of a phone call
                int call = AudioManager.STREAM_VOICE_CALL;
                a.setStreamVolume(call, Math.max(a.getStreamMinVolume(call), Math.round((float) to / most * a.getStreamMaxVolume(call))), 0);
            }
        }
        int is = a.getStreamVolume(music);
        return new JSONObject().put("was", Math.round(was * 100f / most)).put("level", Math.round(is * 100f / most)).put("muted", a.isStreamMute(music)).put("fixed", a.isVolumeFixed());
    }
}
