package arcon.phone;

import android.Manifest;
import android.app.ActivityManager;
import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.SearchManager;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.Resources;
import android.database.Cursor;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.PersistableBundle;
import android.os.PowerManager;
import android.os.StatFs;
import android.os.SystemClock;
import android.provider.ContactsContract.CommonDataKinds.Phone;
import android.provider.MediaStore;
import android.provider.Settings;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import android.view.KeyEvent;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * What ARCON does on this phone besides its volume (Reach.java). What words mean is decided at home, in phone.py; here it is
 * only carried out, and the answer says how things are now. "need" in an answer: the user has to allow that first, and the
 * phone's own page for it is open. Nothing here sends a message, makes a call or deletes anything but notifications.
 */
final class Does {
    private static final Set<String> SCHEMES = Set.of("https", "http", "obsidian", "geo", "google.navigation", "spotify", "whatsapp", "tel", "smsto", "shazam");

    private Does() {}

    static JSONObject order(JSONObject o) throws JSONException {
        switch (o.optString("what")) {
            case "apps": return apps();
            case "start": return start(o);
            case "home": return go(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME));
            case "play": return play(o);
            case "media": return media(o);
            case "state": return state();
            case "light": return light(o);
            case "ring": return ring(o);
            case "torch": return torch(o.getBoolean("on"));
            case "person": return person(o);
            case "copy": return copy(o);
            case "find": return find(o);
            case "notices": return notices();
            case "clear": return clear(o.getJSONArray("ids"));
            case "flip": return Switches.flip(o);
            case "touch": return Touch.order(o);
            case "dark_after": return darkAfter(o);
            case "alarm": return alarm(o);
            default: return new JSONObject().put("error", "unknown");
        }
    }

    private static <T> T the(Class<T> service) { return App.app.getSystemService(service); }
    private static JSONObject done() { return new JSONObject(); }

    // -- alarms: the phone's own Clock app rings, also without ARCON and without a network -------------------

    /** The next alarm of the Clock app itself, or 0. Other apps use the same list for things that never ring. */
    private static long nextOf(String clock) {
        android.app.AlarmManager.AlarmClockInfo next = the(android.app.AlarmManager.class).getNextAlarmClock();
        return next != null && next.getShowIntent() != null && clock.equals(next.getShowIntent().getCreatorPackage()) ? next.getTriggerTime() : 0;
    }

    /** hour, minute, at (when it rings first), name, days (1 is Sunday). "sure" only if the Clock app has it: its next alarm has changed to this one. */
    private static JSONObject alarm(JSONObject o) throws JSONException {
        Intent i = new Intent(android.provider.AlarmClock.ACTION_SET_ALARM);
        ResolveInfo who = App.app.getPackageManager().resolveActivity(i, PackageManager.MATCH_DEFAULT_ONLY);
        if (who == null) return new JSONObject().put("none", true);
        String clock = who.activityInfo.packageName;
        i.setPackage(clock).putExtra(android.provider.AlarmClock.EXTRA_HOUR, o.getInt("hour")).putExtra(android.provider.AlarmClock.EXTRA_MINUTES, o.getInt("minute"))
            .putExtra(android.provider.AlarmClock.EXTRA_SKIP_UI, true).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (!o.optString("name").isEmpty()) i.putExtra(android.provider.AlarmClock.EXTRA_MESSAGE, o.getString("name"));
        JSONArray days = o.optJSONArray("days");
        if (days != null && days.length() > 0) {
            java.util.ArrayList<Integer> all = new java.util.ArrayList<>();
            for (int n = 0; n < days.length(); n++) all.add(days.getInt(n));
            i.putExtra(android.provider.AlarmClock.EXTRA_DAYS, all);
        }
        long before = nextOf(clock), at = o.getLong("at");
        try { App.app.startActivity(i); } catch (RuntimeException e) {
            Log.w("ARCON", "The Clock app did not take the alarm: " + e.getClass().getSimpleName());
            return new JSONObject().put("none", true);
        }
        boolean sure = false;
        for (int n = 0; n < 50 && !sure; n++) {
            android.os.SystemClock.sleep(100);
            long now = nextOf(clock), early = at - now; // Xiaomi's lists it an hour and a quarter of an hour before as well
            sure = now != before && (early == 0 || early == 15 * 60_000L || early == 60 * 60_000L);
        }
        Log.i("ARCON", "Alarm given to the Clock app, " + (sure ? "and it is there" : "but not seen"));
        return new JSONObject().put("sure", sure);
    }

    // -- opening things --------------------------------------------------------------------------------------

    private static JSONObject go(Intent i) throws JSONException {
        Page.leaving(); // it speaks on while its window makes room
        try {
            App.app.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } catch (RuntimeException e) { // nothing can open it, or it may not be opened from outside
            Log.i("ARCON", "Could not start something: " + e.getClass().getSimpleName());
            return new JSONObject().put("none", true);
        }
        boolean locked = the(KeyguardManager.class).isKeyguardLocked();
        if (locked) new Handler(Looper.getMainLooper()).post(() -> { if (Hud.now != null) Hud.now.unlock(); }); // it waits behind the lock screen
        return new JSONObject().put("locked", locked);
    }

    /** What the home screen shows. Two apps can have the same name; the one that opens YouTube's links comes first. */
    private static JSONObject apps() throws JSONException {
        PackageManager all = App.app.getPackageManager();
        ResolveInfo tube = all.resolveActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/watch?v=a")), PackageManager.MATCH_DEFAULT_ONLY);
        String first = tube == null ? "" : tube.activityInfo.packageName;
        JSONArray before = new JSONArray(), after = new JSONArray();
        for (ResolveInfo r : all.queryIntentActivities(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)) {
            if (r.activityInfo.packageName.equals(App.app.getPackageName())) continue;
            JSONObject app = new JSONObject().put("name", String.valueOf(r.loadLabel(all))).put("id", r.activityInfo.packageName + "/" + r.activityInfo.name);
            (r.activityInfo.packageName.equals(first) ? before : after).put(app);
        }
        for (int i = 0; i < after.length(); i++) before.put(after.get(i));
        return new JSONObject().put("apps", before);
    }

    /** app: one from the list. Or action, url, in (a package) and extras. The first of several actions that this phone knows is taken. */
    private static JSONObject start(JSONObject o) throws JSONException {
        if (o.has("app")) {
            return go(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setComponent(ComponentName.unflattenFromString(o.getString("app")))
                .addFlags(Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED));
        }
        JSONArray actions = o.optJSONArray("actions");
        if (actions == null) actions = new JSONArray().put(o.optString("action", Intent.ACTION_VIEW));
        JSONObject last = new JSONObject().put("none", true);
        for (int n = 0; n < actions.length() && last.has("none"); n++) {
            String action = actions.getString(n);
            boolean ours = action.equals(Intent.ACTION_VIEW) || action.equals(Intent.ACTION_DIAL) || action.equals(Intent.ACTION_SENDTO) || action.equals(android.provider.AlarmClock.ACTION_SHOW_ALARMS) || action.startsWith("android.settings.") || action.startsWith("android.media.action.");
            if (!ours) continue;
            Intent i = new Intent(action);
            if (o.has("url")) {
                Uri u = Uri.parse(o.getString("url"));
                if (!SCHEMES.contains(String.valueOf(u.getScheme()))) continue;
                i.setData(u);
            }
            if (o.has("in")) i.setPackage(o.getString("in"));
            JSONObject extras = o.optJSONObject("extras");
            if (extras != null) for (Iterator<String> k = extras.keys(); k.hasNext(); ) {
                String key = k.next();
                Object value = extras.get(key);
                if (value instanceof Integer) i.putExtra(key, (int) value); else if (value instanceof Boolean) i.putExtra(key, (boolean) value); else i.putExtra(key, String.valueOf(value));
            }
            last = go(i);
        }
        return last;
    }

    // -- what the user has to allow --------------------------------------------------------------------------

    static boolean may(String what) {
        switch (what) {
            case "light": return Settings.System.canWrite(App.app);
            case "quiet": return the(NotificationManager.class).isNotificationPolicyAccessGranted();
            case "notices": return the(NotificationManager.class).isNotificationListenerAccessGranted(new ComponentName(App.app, Notes.class));
            case "contacts": return Page.allowed(Manifest.permission.READ_CONTACTS);
            case "hands": return Touch.allowed();
            default: return false;
        }
    }

    /** The phone's own page for one of these. Contacts are asked for by a window of the phone, see Page.java. */
    static Intent page(String what) {
        Uri us = Uri.parse("package:" + App.app.getPackageName());
        switch (what) {
            case "light": return new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS, us);
            case "quiet": return new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS);
            case "notices": return new Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                .putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, new ComponentName(App.app, Notes.class).flattenToString());
            case "hands": return new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
            default: return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, us);
        }
    }

    static JSONObject need(String what) throws JSONException {
        Page.allow(what);
        return new JSONObject().put("need", what);
    }

    // -- music -----------------------------------------------------------------------------------------------

    /** What plays, or played last. null if the user has not allowed ARCON to see it, or if there is nothing. */
    private static MediaController player(String in) {
        if (!may("notices")) return null;
        try {
            MediaController first = null;
            for (MediaController c : the(MediaSessionManager.class).getActiveSessions(new ComponentName(App.app, Notes.class))) {
                if (c.getPackageName().equals(App.app.getPackageName()) || !in.isEmpty() && !c.getPackageName().equals(in)) continue;
                if (plays(c)) return c;
                if (first == null) first = c;
            }
            return first;
        } catch (SecurityException e) { return null; }
    }

    private static boolean plays(MediaController c) {
        PlaybackState s = c == null ? null : c.getPlaybackState();
        return s != null && (s.getState() == PlaybackState.STATE_PLAYING || s.getState() == PlaybackState.STATE_BUFFERING);
    }

    private static String told(MediaController c, String... names) {
        MediaMetadata m = c == null ? null : c.getMetadata();
        if (m != null) for (String name : names) { String s = m.getString(name); if (s != null && !s.trim().isEmpty()) return s.trim(); }
        return "";
    }

    private static String title(MediaController c) { return told(c, MediaMetadata.METADATA_KEY_TITLE, MediaMetadata.METADATA_KEY_DISPLAY_TITLE); }

    private static JSONObject song(MediaController c, boolean was) throws JSONException {
        JSONObject now = new JSONObject().put("was", was).put("seen", may("notices")).put("playing", c == null ? Others.play() : plays(c));
        if (c == null) return now;
        String app = c.getPackageName();
        try { app = String.valueOf(App.app.getPackageManager().getApplicationLabel(App.app.getPackageManager().getApplicationInfo(app, 0))); } catch (PackageManager.NameNotFoundException e) { /* its package then */ }
        return now.put("title", title(c)).put("artist", told(c, MediaMetadata.METADATA_KEY_ARTIST, MediaMetadata.METADATA_KEY_ALBUM_ARTIST, MediaMetadata.METADATA_KEY_AUTHOR)).put("app", app);
    }

    private static void rest(long ms) { SystemClock.sleep(ms); }

    /** Android's own request to a music app: "play this". in: the app, or none for the phone's own choice. */
    private static String lastUrl = "";

    private static JSONObject play(JSONObject o) throws JSONException {
        if (o.has("url") && !SCHEMES.contains(String.valueOf(Uri.parse(o.getString("url")).getScheme()))) return new JSONObject().put("none", true);
        String in = o.optString("in"), url = o.optString("url"), query = o.optString("query"), kind = o.optString("kind"), title = o.optString("title"), artist = o.optString("artist");
        Bundle about = new Bundle();
        about.putString(SearchManager.QUERY, query);
        about.putString(MediaStore.EXTRA_MEDIA_FOCUS, kind.equals("song") ? "vnd.android.cursor.item/audio" : kind.equals("artist") ? MediaStore.Audio.Artists.ENTRY_CONTENT_TYPE
            : kind.equals("album") ? MediaStore.Audio.Albums.ENTRY_CONTENT_TYPE : kind.equals("playlist") ? "vnd.android.cursor.dir/playlist" : "vnd.android.cursor.item/*");
        if (!artist.isEmpty()) about.putString(MediaStore.EXTRA_MEDIA_ARTIST, artist);
        if (!title.isEmpty()) about.putString(kind.equals("album") ? MediaStore.EXTRA_MEDIA_ALBUM : kind.equals("playlist") ? "android.intent.extra.playlist" : MediaStore.EXTRA_MEDIA_TITLE, title);

        MediaController before = player(in);
        boolean was = before == null ? Others.play() : plays(before);
        String old = title(before);
        boolean locked = false;
        for (int way = 0; way < 2; way++) { // a player that runs already needs no window; otherwise the app comes up
            if (way == 0) {
                PlaybackState s = before == null ? null : before.getPlaybackState();
                if (in.isEmpty() || s == null || (s.getActions() & (url.isEmpty() ? PlaybackState.ACTION_PLAY_FROM_SEARCH : PlaybackState.ACTION_PLAY_FROM_URI)) == 0) continue;
                if (url.isEmpty()) before.getTransportControls().playFromSearch(query, about);
                else before.getTransportControls().playFromUri(Uri.parse(url.replace(":play", "")), new Bundle());
            } else {
                Intent i = url.isEmpty() ? new Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH).putExtras(about) : new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                if (!in.isEmpty()) i.setPackage(in);
                JSONObject went = go(i);
                if (went.has("none")) return went;
                locked = went.optBoolean("locked");
            }
            long began = SystemClock.elapsedRealtime(), end = began + (way == 0 ? 3500 : 7000);
            boolean pressed = !url.equals(lastUrl) || url.isEmpty();
            Others.expected();
            int steady = 0;
            while (SystemClock.elapsedRealtime() < end) {
                rest(200);
                MediaController c = player(in);
                boolean on = c != null ? plays(c) && (!was || !title(c).equals(old) || steady > 12) : Others.play() && (!was || !url.isEmpty() && SystemClock.elapsedRealtime() - began > 2500);
                if (!on && !pressed && SystemClock.elapsedRealtime() - began > 3000) { key(KeyEvent.KEYCODE_MEDIA_PLAY); pressed = true; } // its page was open already, so the link did nothing
                steady = on || c != null && plays(c) ? steady + 1 : 0;
                if (on && steady > 2) lastUrl = url;
                if (on && steady > 2) return song(c, was).put("started", true).put("locked", locked);
            }
        }
        return song(player(in), was).put("started", false).put("locked", locked);
    }

    private static void key(int code) {
        AudioManager a = the(AudioManager.class);
        a.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, code));
        a.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, code));
    }

    /** A player that has not played since it was started does not get the phone's play button, so it is pressed for this one alone. */
    private static void press(String in, int code) {
        Intent i = new Intent(Intent.ACTION_MEDIA_BUTTON).setPackage(in);
        for (ResolveInfo r : App.app.getPackageManager().queryBroadcastReceivers(i, 0)) {
            for (int way : new int[] { KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP })
                App.app.sendBroadcast(new Intent(i).setClassName(in, r.activityInfo.name).putExtra(Intent.EXTRA_KEY_EVENT, new KeyEvent(way, code)));
            return;
        }
    }

    /** Without a look at the players: the buttons are pressed, and what begins or ends then was the music. */
    private static JSONObject blind(String what, boolean was, String in) throws JSONException {
        boolean pause = what.equals("pause");
        int code = pause ? KeyEvent.KEYCODE_MEDIA_PAUSE : what.equals("resume") ? KeyEvent.KEYCODE_MEDIA_PLAY : what.equals("next") ? KeyEvent.KEYCODE_MEDIA_NEXT : KeyEvent.KEYCODE_MEDIA_PREVIOUS;
        Set<Integer> before = Others.on();
        if (pause ? before.isEmpty() : what.equals("resume") && was) return song(null, was);
        if (!pause) Others.expected();
        key(code);
        boolean cold = what.equals("resume") && !in.isEmpty(), changed = false;
        for (int i = 0; i < (cold ? 34 : 12) && !changed; i++) {
            rest(150);
            if (cold && i == 8) press(in, code);
            Set<Integer> now = Others.on();
            if (pause) { changed = !now.containsAll(before); continue; }
            now.removeAll(before);
            changed = !now.isEmpty();
            if (changed) Others.songs(now);
            else if (was && i > 3) break; // the next song came through the same sound
        }
        return song(null, was || pause && changed).put("playing", pause ? !changed && Others.play() : changed || Others.play());
    }

    private static JSONObject media(JSONObject o) throws JSONException {
        String what = o.optString("do");
        MediaController c = player("");
        boolean was = c == null ? Others.play() : plays(c);
        if (what.equals("what")) return song(c, was);
        if ((what.equals("jump") || what.equals("restart")) && !may("notices")) return need("notices");
        if (c == null && !may("notices")) return blind(what, was, o.optString("in"));
        String old = title(c);
        MediaController.TransportControls t = c == null ? null : c.getTransportControls();
        switch (what) {
            case "pause": if (!was) return song(c, false); if (t != null) t.pause(); else key(KeyEvent.KEYCODE_MEDIA_PAUSE); break;
            case "resume": if (was) return song(c, true); if (t != null) t.play(); else key(KeyEvent.KEYCODE_MEDIA_PLAY); break;
            case "next": if (t != null) t.skipToNext(); else key(KeyEvent.KEYCODE_MEDIA_NEXT); break;
            case "previous": if (t != null) { t.seekTo(0); rest(150); t.skipToPrevious(); } else key(KeyEvent.KEYCODE_MEDIA_PREVIOUS); break; // later in a song, "previous" would only begin it again
            case "restart": if (t != null) t.seekTo(0); break;
            case "jump": {
                PlaybackState s = c == null ? null : c.getPlaybackState();
                if (s == null) break;
                long at = s.getPosition() + (plays(c) ? (long) ((SystemClock.elapsedRealtime() - s.getLastPositionUpdateTime()) * s.getPlaybackSpeed()) : 0);
                t.seekTo(Math.max(0, o.has("to") ? o.getLong("to") * 1000 : at + o.getLong("by") * 1000));
                break;
            }
            default: return new JSONObject().put("error", "unknown");
        }
        boolean on = !what.equals("pause"), another = what.equals("next") || what.equals("previous");
        boolean cold = what.equals("resume") && t == null && !o.optString("in").isEmpty();
        if (on) Others.expected();
        for (int i = 0; i < (cold ? 34 : 12); i++) {
            rest(150);
            if (cold && i == 8) press(o.getString("in"), KeyEvent.KEYCODE_MEDIA_PLAY);
            c = player("");
            boolean now = c == null ? Others.play() : plays(c);
            if (now == on && (!another || c == null || !title(c).equals(old))) break;
        }
        return song(c, was);
    }

    // -- the phone itself ------------------------------------------------------------------------------------

    private static JSONObject state() throws JSONException {
        Intent b = App.app.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        StatFs disk = new StatFs(Environment.getDataDirectory().getPath());
        ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo();
        the(ActivityManager.class).getMemoryInfo(memory);
        JSONObject now = new JSONObject().put("disk", disk.getTotalBytes()).put("disk_free", disk.getAvailableBytes()).put("memory", memory.totalMem).put("memory_free", memory.availMem)
            .put("maker", Build.MANUFACTURER).put("model", Build.MODEL).put("android", Build.VERSION.RELEASE).put("chip", Build.SOC_MODEL).put("up", SystemClock.elapsedRealtime() / 1000)
            .put("ringer", the(AudioManager.class).getRingerMode()).put("dnd", the(NotificationManager.class).getCurrentInterruptionFilter() > NotificationManager.INTERRUPTION_FILTER_ALL)
            .put("light", lightNow()).put("music", Others.play()).put("net", net())
            .put("may", new JSONObject().put("light", may("light")).put("quiet", may("quiet")).put("notices", may("notices")).put("contacts", may("contacts")).put("hands", may("hands")))
            .put("switches", Switches.all());
        if (b != null) {
            now.put("battery", Math.round(100f * b.getIntExtra(BatteryManager.EXTRA_LEVEL, 0) / Math.max(1, b.getIntExtra(BatteryManager.EXTRA_SCALE, 100))))
                .put("plugged", b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0).put("full", b.getIntExtra(BatteryManager.EXTRA_STATUS, 0) == BatteryManager.BATTERY_STATUS_FULL)
                .put("heat", b.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) / 10.0).put("full_in", the(BatteryManager.class).computeChargeTimeRemaining() / 1000);
        }
        return now;
    }

    @SuppressWarnings("deprecation")
    private static String net() {
        ConnectivityManager all = the(ConnectivityManager.class);
        String best = "";
        for (Network n : all.getAllNetworks()) { // Tailscale's own network lies over the real one
            NetworkCapabilities c = all.getNetworkCapabilities(n);
            if (c == null || c.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return "wifi";
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) best = "mobile";
        }
        return best;
    }

    /** The slider is not even: half way is far less than half the light. This is how Android itself works it out. */
    private static final double HALF = 0.5, LA = 0.17883277, LB = 0.28466892, LC = 0.55991073;

    private static int most() {
        int id = Resources.getSystem().getIdentifier("config_screenBrightnessSettingMaximum", "integer", "android");
        int most = id == 0 ? 255 : Resources.getSystem().getInteger(id);
        return most < 100 ? 255 : most;
    }

    private static int lightNow() {
        double x = Math.max(0, (Settings.System.getInt(App.app.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 0) - 1.0) / (most() - 1)) * 12;
        return (int) Math.round(100 * Math.min(1, x <= 1 ? Math.sqrt(x) * HALF : LA * Math.log(x - LB) + LC));
    }

    private static JSONObject light(JSONObject o) throws JSONException {
        if (!may("light")) return need("light");
        int was = lightNow(), to = Math.max(0, Math.min(100, o.has("level") ? o.getInt("level") : was + o.getInt("by")));
        double v = to / 100.0, x = (v <= HALF ? v / HALF * (v / HALF) : Math.exp((v - LC) / LA) + LB) / 12;
        Settings.System.putInt(App.app.getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, (int) Math.round(1 + Math.min(1, x) * (most() - 1)));
        return new JSONObject().put("was", was).put("level", to);
    }

    /** After how many seconds the screen goes dark by itself. */
    private static JSONObject darkAfter(JSONObject o) throws JSONException {
        ContentResolver all = App.app.getContentResolver();
        int was = Settings.System.getInt(all, Settings.System.SCREEN_OFF_TIMEOUT, 60_000) / 1000;
        if (o.has("seconds")) {
            if (!may("light")) return need("light");
            Settings.System.putInt(all, Settings.System.SCREEN_OFF_TIMEOUT, Math.max(15, Math.min(1800, o.getInt("seconds"))) * 1000);
        }
        return new JSONObject().put("was", was).put("now", Settings.System.getInt(all, Settings.System.SCREEN_OFF_TIMEOUT, 60_000) / 1000);
    }

    /** do: silent, vibrate, normal; or dnd with on. */
    private static JSONObject ring(JSONObject o) throws JSONException {
        AudioManager a = the(AudioManager.class);
        NotificationManager n = the(NotificationManager.class);
        int was = a.getRingerMode();
        boolean dnd = n.getCurrentInterruptionFilter() > NotificationManager.INTERRUPTION_FILTER_ALL;
        String what = o.optString("do");
        if (!may("quiet") && (what.equals("dnd") || what.equals("silent") || dnd)) return need("quiet");
        if (what.equals("dnd")) n.setInterruptionFilter(o.getBoolean("on") ? NotificationManager.INTERRUPTION_FILTER_PRIORITY : NotificationManager.INTERRUPTION_FILTER_ALL);
        else a.setRingerMode(what.equals("silent") ? AudioManager.RINGER_MODE_SILENT : what.equals("vibrate") ? AudioManager.RINGER_MODE_VIBRATE : AudioManager.RINGER_MODE_NORMAL);
        return new JSONObject().put("was", was).put("dnd", dnd).put("now", a.getRingerMode());
    }

    private static JSONObject torch(boolean on) throws JSONException {
        CameraManager all = the(CameraManager.class);
        try {
            for (String id : all.getCameraIdList()) {
                CameraCharacteristics c = all.getCameraCharacteristics(id);
                if (!Boolean.TRUE.equals(c.get(CameraCharacteristics.FLASH_INFO_AVAILABLE)) || !Integer.valueOf(CameraCharacteristics.LENS_FACING_BACK).equals(c.get(CameraCharacteristics.LENS_FACING))) continue;
                all.setTorchMode(id, on);
                return done();
            }
        } catch (CameraAccessException e) { return new JSONObject().put("busy", true); } // the camera app has it
        return new JSONObject().put("none", true);
    }

    private static JSONObject copy(JSONObject o) {
        ClipData clip = ClipData.newPlainText("ARCON", o.optString("text"));
        if (o.optBoolean("secret")) { // the phone does not show it in the corner then
            PersistableBundle more = new PersistableBundle();
            more.putBoolean("android.content.extra.IS_SENSITIVE", true); // ClipDescription.EXTRA_IS_SENSITIVE from Android 13 on
            clip.getDescription().setExtras(more);
        }
        the(ClipboardManager.class).setPrimaryClip(clip);
        return done();
    }

    // -- people ----------------------------------------------------------------------------------------------

    /**
     * how: call (the number stands in the phone app, and the user presses call), whatsapp or sms (the message is written, and
     * the user presses send). Numbers are looked up here and do not leave the phone.
     */
    private static JSONObject person(JSONObject o) throws JSONException {
        String how = o.optString("how"), number = o.optString("number"), name = o.optString("name"), text = o.optString("text");
        JSONObject about = new JSONObject();
        if (number.isEmpty() && !name.isEmpty()) {
            if (!may("contacts")) {
                if (how.equals("call")) return need("contacts");
                about.put("may", false); // WhatsApp asks who should get it
            } else {
                Map<String, String> found = numbers(name);
                if (found.size() > 1) return about.put("several", new JSONArray(found.keySet()));
                for (Map.Entry<String, String> one : found.entrySet()) { about.put("name", one.getKey()); number = one.getValue(); }
                if (found.isEmpty()) {
                    about.put("nobody", true);
                    if (how.equals("call")) return about;
                }
            }
        }
        String digits = number.replaceAll("[^0-9+]", "");
        if (!digits.startsWith("+") && digits.replaceFirst("^0", "").length() == 10) digits = "+" + o.optString("code") + digits.replaceFirst("^0", "");
        Intent i;
        if (how.equals("call")) i = new Intent(Intent.ACTION_DIAL, Uri.fromParts("tel", number, null));
        else if (how.equals("sms")) i = new Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", number, null)).putExtra("sms_body", text);
        else i = new Intent(Intent.ACTION_VIEW, Uri.parse("whatsapp://send?" + (digits.isEmpty() ? "" : "phone=" + digits.replace("+", "") + "&") + "text=" + Uri.encode(text)));
        JSONObject went = go(i);
        for (Iterator<String> k = went.keys(); k.hasNext(); ) { String key = k.next(); about.put(key, went.get(key)); }
        return about.put("number", !number.isEmpty());
    }

    /** Whom a name can mean, with one number for each. One who has exactly this name is the only one. */
    private static Map<String, String> numbers(String name) {
        Map<String, String> found = new LinkedHashMap<>(), near = new LinkedHashMap<>();
        String said = name.toLowerCase(Locale.ROOT).trim();
        double best = 0.72;
        try (Cursor c = App.app.getContentResolver().query(Phone.CONTENT_URI, new String[] {Phone.DISPLAY_NAME, Phone.NUMBER, Phone.NORMALIZED_NUMBER}, null, null, Phone.IS_SUPER_PRIMARY + " DESC, " + Phone.TIMES_CONTACTED + " DESC")) {
            while (c != null && c.moveToNext()) {
                String who = c.getString(0), number = c.getString(2) != null ? c.getString(2) : c.getString(1);
                if (who == null || number == null) continue;
                String low = who.toLowerCase(Locale.ROOT).trim();
                if (low.equals(said)) { Map<String, String> only = new LinkedHashMap<>(); only.put(who, number); return only; }
                if ((" " + low + " ").contains(" " + said + " ")) { if (found.size() < 4) found.putIfAbsent(who, number); continue; }
                for (String word : (low + "|" + low.replace(' ', '|')).split("\\|")) { // misheard: "Preeya"
                    double like = alike(word, said);
                    if (like < best) continue;
                    if (like > best) near.clear();
                    best = like;
                    if (near.size() < 3) near.putIfAbsent(who, number);
                }
            }
        }
        return found.isEmpty() ? near : found;
    }

    /** 1 for the same word, 0 for nothing in common. */
    static double alike(String a, String b) {
        int[] row = new int[b.length() + 1];
        for (int j = 0; j <= b.length(); j++) row[j] = j;
        for (int i = 1; i <= a.length(); i++) {
            int corner = row[0];
            row[0] = i;
            for (int j = 1; j <= b.length(); j++) {
                int above = row[j];
                row[j] = Math.min(Math.min(row[j] + 1, row[j - 1] + 1), corner + (a.charAt(i - 1) == b.charAt(j - 1) ? 0 : 1));
                corner = above;
            }
        }
        return 1 - row[b.length()] / (double) Math.max(1, Math.max(a.length(), b.length()));
    }

    // -- "find my phone" -------------------------------------------------------------------------------------

    private static MediaPlayer bell;
    private static final Handler main = new Handler(Looper.getMainLooper());

    /** Rings as loud as an alarm, also when the phone is silent, until somebody takes it, opens ARCON or half a minute is over. */
    private static synchronized JSONObject find(JSONObject o) throws JSONException {
        quiet();
        if (!o.optBoolean("on", true)) return done();
        AudioManager a = the(AudioManager.class);
        final int alarm = AudioManager.STREAM_ALARM, was = a.getStreamVolume(alarm);
        boolean loud = o.optBoolean("loud", true);
        MediaPlayer p = new MediaPlayer();
        try {
            Uri sound = RingtoneManager.getActualDefaultRingtoneUri(App.app, RingtoneManager.TYPE_ALARM);
            if (sound == null) sound = RingtoneManager.getActualDefaultRingtoneUri(App.app, RingtoneManager.TYPE_RINGTONE);
            p.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
            p.setDataSource(App.app, sound);
            p.setLooping(true);
            p.prepare();
        } catch (IOException | RuntimeException e) { p.release(); return new JSONObject().put("error", "no sound to ring with"); }
        if (loud) a.setStreamVolume(alarm, a.getStreamMaxVolume(alarm), 0); else p.setVolume(0, 0);
        p.start();
        bell = p;
        PowerManager power = the(PowerManager.class);
        boolean lit = power.isInteractive();
        the(NotificationManager.class).notify(3, new Notification.Builder(App.app, App.NEWS).setSmallIcon(R.drawable.badge).setContentTitle("Here I am").setContentText("Tap to stop the ringing").setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(App.app, 3, Hud.intent(App.app, "icon"), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT)).build());
        long end = SystemClock.elapsedRealtime() + 30_000;
        main.postDelayed(new Runnable() {
            @Override public void run() {
                if (bell == p && SystemClock.elapsedRealtime() < end && (lit || !power.isInteractive())) { main.postDelayed(this, 400); return; }
                if (bell == p) quiet();
                if (loud) a.setStreamVolume(alarm, was, 0);
            }
        }, 1500); // the notification itself can light the screen
        return new JSONObject().put("lit", lit);
    }

    static synchronized void quiet() {
        if (bell == null) return;
        bell.stop();
        bell.release();
        bell = null;
        the(NotificationManager.class).cancel(3);
    }

    // -- notifications ---------------------------------------------------------------------------------------

    private static JSONObject notices() throws JSONException {
        if (!may("notices")) return need("notices");
        JSONArray all = new JSONArray();
        PackageManager apps = App.app.getPackageManager();
        for (StatusBarNotification n : Notes.shown()) {
            Notification what = n.getNotification();
            if (n.isOngoing() || (what.flags & Notification.FLAG_GROUP_SUMMARY) != 0 || n.getPackageName().equals(App.app.getPackageName())) continue;
            CharSequence title = what.extras.getCharSequence(Notification.EXTRA_TITLE), text = what.extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
            if (text == null) text = what.extras.getCharSequence(Notification.EXTRA_TEXT);
            if (title == null && text == null) continue;
            String app = n.getPackageName();
            try { app = String.valueOf(apps.getApplicationLabel(apps.getApplicationInfo(app, 0))); } catch (PackageManager.NameNotFoundException e) { /* its package then */ }
            all.put(new JSONObject().put("id", n.getKey()).put("app", app).put("title", title == null ? "" : title.toString()).put("text", text == null ? "" : text.toString()).put("at", n.getPostTime() / 1000));
        }
        return new JSONObject().put("notices", all);
    }

    private static JSONObject clear(JSONArray ids) throws JSONException {
        if (!may("notices")) return need("notices");
        String[] keys = new String[ids.length()];
        for (int i = 0; i < keys.length; i++) keys[i] = ids.getString(i);
        Notes.clear(keys);
        return done();
    }
}
