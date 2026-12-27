package arcon.phone;

import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.AudioPlaybackConfiguration;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * What other apps play. Android tells everybody that something plays, but not who plays it. So a sound that begins just when
 * ARCON opens is taken for ARCON's own, and every other one for music. When ARCON's call begins, a player may have to open its
 * sound anew: one that begins right after a song's has ended is the song's. While ARCON listens, the others are turned down.
 */
final class Others {
    private static final Pattern NUMBER = Pattern.compile("piid:(\\d+)");
    /** By the number of a sound: whether it is ARCON's own. */
    private static final Map<Integer, Boolean> ours = new HashMap<>();
    /** The songs' sounds that were on when it was looked at last, and when one of them ended. */
    private static Set<Integer> songs = new HashSet<>();
    private static long opened = -10000, ended = -10000;
    private static AudioFocusRequest quiet;

    private static AudioManager audio() { return App.app.getSystemService(AudioManager.class); }

    static void watch() {
        audio().registerAudioPlaybackCallback(new AudioManager.AudioPlaybackCallback() {
            @Override public void onPlaybackConfigChanged(List<AudioPlaybackConfiguration> all) { sort(all); }
        }, new Handler(Looper.getMainLooper()));
        sort(audio().getActivePlaybackConfigurations());
    }

    /** ARCON is about to open its own sound. */
    static synchronized void opens() { sort(audio().getActivePlaybackConfigurations()); opened = SystemClock.elapsedRealtime(); }
    /** A song was asked for, so what begins now is the song. */
    static synchronized void expected() { sort(audio().getActivePlaybackConfigurations()); opened = -10000; }

    private static int number(AudioPlaybackConfiguration c) {
        Matcher m = NUMBER.matcher(c.toString());
        return m.find() ? Integer.parseInt(m.group(1)) : c.hashCode();
    }

    private static synchronized boolean sort(List<AudioPlaybackConfiguration> all) {
        long now = SystemClock.elapsedRealtime();
        Set<Integer> on = numbers(all), play = new HashSet<>();
        if (!on.containsAll(songs)) ended = now;
        if (ours.size() > 500) ours.keySet().retainAll(on);
        for (int n : on) {
            if (!ours.containsKey(n)) ours.put(n, now - opened < 2500 && now - ended > 1200);
            if (!ours.get(n)) play.add(n);
        }
        songs = play;
        return !play.isEmpty();
    }

    private static Set<Integer> numbers(List<AudioPlaybackConfiguration> all) {
        Set<Integer> on = new HashSet<>();
        for (AudioPlaybackConfiguration c : all) if (c.getAudioAttributes().getUsage() == AudioAttributes.USAGE_MEDIA) on.add(number(c));
        return on;
    }

    /** The numbers of all sounds that are on, ARCON's own too. */
    static Set<Integer> on() { return numbers(audio().getActivePlaybackConfigurations()); }
    /** These began when a song was asked for. */
    static synchronized void songs(Set<Integer> these) { for (int n : these) ours.put(n, false); }

    /** Whether another app plays something. */
    static boolean play() { return sort(audio().getActivePlaybackConfigurations()); }

    /** Turns other apps down while the user talks to ARCON. Android turns them up again by itself. */
    static synchronized void turnDown(boolean on) {
        if (on == (quiet != null)) return;
        if (!on) { audio().abandonAudioFocusRequest(quiet); quiet = null; return; }
        quiet = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setOnAudioFocusChangeListener(change -> { }).build();
        audio().requestAudioFocus(quiet);
    }
}
