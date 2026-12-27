package arcon.phone;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.MediaRecorder;
import android.os.IBinder;
import android.os.Process;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;

/**
 * Listens for "Hey ARCON", and keeps the app awake while ARCON works. Everything said stays in the phone's memory for two
 * seconds and is then forgotten. Only after the name is it handed to the page, which talks to the home server.
 */
public final class Ears extends Service {
    private static final int LONGEST = 14 * Name.RATE;
    private static Ears now;
    private static boolean busy;
    private static final Object lock = new Object();
    /** The page has the microphone. */
    private static boolean lent;
    private static boolean away;
    /** What was said from the name on. */
    private static short[] kept;
    private static int keptLength;
    /**
     * While the page listens: the microphone as it is. Android's own sound for calls is cleaned so much that a soft voice, or
     * one 25 cm away, loses its consonants. The page takes this one instead whenever ARCON does not talk (hold.js).
     */
    private static final short[] clear = new short[Name.RATE];
    private static int clearLength;
    /** Another app plays, or a headset is on: then only the cleaned sound is the user's voice alone. */
    private static volatile boolean mixed;
    private static long askedAt;

    private volatile boolean on;
    private Thread thread;

    // -- for the page -----------------------------------------------------------------------------------

    /** The page's microphone is open: what was heard since the name, as text, and no more listening here. */
    static String handOver() {
        synchronized (lock) {
            lent = true;
            clearLength = 0;
            askedAt = SystemClock.elapsedRealtime();
            Others.turnDown(true);
            if (kept == null) return "";
            String all = text(kept, keptLength);
            kept = null;
            return all;
        }
    }

    /** For the page, many times a second: what the microphone heard since the last time. */
    static String clear() {
        synchronized (lock) {
            askedAt = SystemClock.elapsedRealtime();
            String all = !lent || mixed || clearLength == 0 ? "" : text(clear, clearLength);
            clearLength = 0;
            return all;
        }
    }

    private static String text(short[] sound, int n) {
        byte[] b = new byte[n * 2];
        for (int i = 0; i < n; i++) { b[2 * i] = (byte) sound[i]; b[2 * i + 1] = (byte) (sound[i] >> 8); }
        return Base64.encodeToString(b, Base64.NO_WRAP);
    }

    /** Somebody else in the app needs the microphone for itself: Teach.java. */
    static void letGo() { handOver(); synchronized (lock) { away = true; } }

    static void free() { synchronized (lock) { lent = away = false; kept = null; Others.turnDown(false); lock.notifyAll(); } }
    static void busy(boolean on) { if (on) Others.opens(); busy = on; update(); }

    static boolean wanted() { return !Page.test && App.named() && Page.allowed(Manifest.permission.RECORD_AUDIO); }

    /** Starts or stops, as the user and the page want it. */
    static void update() {
        Intent i = new Intent(App.app, Ears.class);
        try {
            if (busy || wanted()) App.app.startForegroundService(i); else App.app.stopService(i);
        } catch (RuntimeException e) { Log.w("ARCON", "Not allowed to listen from the background: " + e.getMessage()); }
    }

    /** With what it has just learned. */
    static void again() { Ears e = now; if (e != null) { e.stopListening(); update(); } }

    // -- the service --------------------------------------------------------------------------------------

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public int onStartCommand(Intent i, int flags, int id) {
        now = this;
        boolean mic = Page.allowed(Manifest.permission.RECORD_AUDIO), listen = wanted();
        String text = busy ? "Working for you" : "Say \"Hey ARCON\"";
        Notification n = new Notification.Builder(this, App.WORKING).setSmallIcon(R.drawable.badge).setContentTitle(text).setOngoing(true).setShowWhen(false)
            .setContentIntent(PendingIntent.getActivity(this, 1, Hud.intent(this, "icon"), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT)).build();
        try {
            startForeground(1, n, mic ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE | ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK : ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        } catch (RuntimeException e) { // Android brought it back by itself, but does not let it listen
            Log.w("ARCON", "Cannot listen now: " + e.getMessage());
            stopSelf();
            return START_NOT_STICKY;
        }
        Reach.start();
        if (listen) Page.of(this); // ready before it is called, so that it comes at once
        if (listen && thread == null) { on = true; thread = new Thread(this::listen, "name"); thread.start(); }
        if (!listen) stopListening();
        return START_STICKY;
    }

    private void stopListening() {
        on = false;
        thread = null;
        synchronized (lock) { lock.notifyAll(); }
    }

    @Override public void onDestroy() { stopListening(); Reach.stop(); if (now == this) now = null; super.onDestroy(); }

    /** Whether the page, or any other app, has the microphone open now. */
    private static boolean recording(AudioRecord mine) {
        for (AudioRecordingConfiguration c : App.app.getSystemService(AudioManager.class).getActiveRecordingConfigurations())
            if (mine == null || c.getClientAudioSessionId() != mine.getAudioSessionId()) return true;
        return false;
    }

    private static boolean headset() {
        for (AudioDeviceInfo d : App.app.getSystemService(AudioManager.class).getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
            int t = d.getType();
            if (t != AudioDeviceInfo.TYPE_BUILTIN_SPEAKER && t != AudioDeviceInfo.TYPE_BUILTIN_EARPIECE && t != AudioDeviceInfo.TYPE_TELEPHONY && t != AudioDeviceInfo.TYPE_BUILTIN_SPEAKER_SAFE) return true;
        }
        return false;
    }

    /** The page listens no more, but did not say so. */
    private static void forgotten() {
        synchronized (lock) {
            Log.w("ARCON", "The page did not give the microphone back");
            lent = false;
        }
        Others.turnDown(false);
    }

    @SuppressLint("MissingPermission")
    private void listen() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO);
        Thread me = Thread.currentThread();
        Name name = new Name(Name.folder());
        AudioRecord mic = null;
        short[] sound = new short[Name.STEP], last = new short[2 * Name.RATE];
        int at = 0, given = 0, unused = 0;
        long calledAt = 0, silent = 0;
        double room = 0, voice = 0; // while the page listens: numbers for the log
        try {
            while (on && thread == me) {
                boolean giving;
                synchronized (lock) {
                    if (lent && away && mic != null) { mic.release(); mic = null; }
                    if (lent && mic == null) { // let go, or it failed. The page has its own
                        lock.wait(1000);
                        unused = lent && !recording(null) ? unused + 1 : 0;
                        if (unused >= 4) forgotten();
                        continue;
                    }
                    giving = lent;
                }
                if (giving && given % 50 == 0) { // every second
                    mixed = headset() || Others.play();
                    unused = recording(mic) ? 0 : unused + 1;
                    if (unused >= 4 && SystemClock.elapsedRealtime() - askedAt > 3000) forgotten();
                }
                if (!giving && given > 0) { // the talk is over
                    Log.i("ARCON", String.format(java.util.Locale.ROOT, "Listened %d s: room %.0f dB, voice %.0f dB%s", given / 50, Name.decibel(room), Name.decibel(voice), mixed ? ", something else was on" : ""));
                    given = unused = 0;
                    room = voice = 0;
                    java.util.Arrays.fill(last, (short) 0);
                }
                if (mic == null) {
                    mic = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, Name.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, 2 * Name.RATE);
                    if (mic.getState() != AudioRecord.STATE_INITIALIZED) { mic.release(); mic = null; Thread.sleep(5000); continue; }
                    mic.startRecording();
                    java.util.Arrays.fill(last, (short) 0);
                }
                int n = mic.read(sound, 0, giving ? Name.RATE / 50 : sound.length);
                if (n <= 0) { mic.release(); mic = null; Thread.sleep(giving ? 100 : 2000); continue; }
                double loud = Name.loud(sound, n);
                // Android gives an app no sound when it thinks that nobody uses it. A new beginning helps, if anything does.
                silent = loud > 0 ? 0 : silent + n;
                if (silent > 20 * Name.RATE && !giving) { Log.w("ARCON", "Android gives it no sound"); silent = 0; mic.release(); mic = null; Thread.sleep(3000); continue; }
                synchronized (lock) {
                    if (lent) {
                        if (n > clear.length - clearLength) clearLength = 0; // the page has not asked for a second
                        System.arraycopy(sound, 0, clear, clearLength, n);
                        clearLength += n;
                        given++;
                        room = room == 0 ? loud : room + (loud - room) * (loud < room ? 0.2 : 0.002);
                        voice = Math.max(loud, voice * 0.9995);
                        continue;
                    }
                    if (kept != null) { // after the name: keep all, until the page has its own microphone
                        int m = Math.min(n, LONGEST - keptLength);
                        System.arraycopy(sound, 0, kept, keptLength, m);
                        keptLength += m;
                        if (System.currentTimeMillis() - calledAt > 13000) kept = null; // the page did not come
                        continue;
                    }
                }
                for (int i = 0; i < n; i++) last[at++ % last.length] = sound[i];
                if (!name.hear(sound, n)) continue;
                calledAt = System.currentTimeMillis();
                synchronized (lock) {
                    kept = new short[LONGEST];
                    keptLength = last.length;
                    for (int i = 0; i < last.length; i++) kept[i] = last[(at + i) % last.length];
                }
                Log.i("ARCON", "Heard its name: " + name.how);
                if (!Assist.call("name")) startActivity(Hud.intent(this, "name"));
            }
        } catch (InterruptedException e) {
            // the end
        } finally {
            if (mic != null) mic.release();
            name.close();
        }
    }
}
