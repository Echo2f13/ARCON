package arcon.phone;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.annotation.SuppressLint;
import android.app.KeyguardManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Path;
import android.graphics.Rect;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction;
import android.view.accessibility.AccessibilityWindowInfo;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * ARCON's hands on this phone: the switches that Android gives to no app, and what is on the screen. It is only there if the user
 * switches ARCON on in the phone's accessibility settings, or has given it the right to do that itself (WRITE_SECURE_SETTINGS, over
 * USB). With that right it is off, and on only while it carries out an order: payment apps rightly refuse a phone on which some app
 * can read and press, and for them it really is gone. The user can take both back at any time.
 * It looks at the screen only while it carries out an order (Does.java); it follows nothing by itself and keeps nothing.
 * It never looks into banks, payments, wallets and password managers, and never types into a password field.
 */
public final class Touch extends AccessibilityService {
    private static volatile Touch now;
    /** What the last look found, so that an order can say "the third one". */
    private static List<AccessibilityNodeInfo> seen = new ArrayList<>();
    private static long seenAt;

    private static final Pattern MONEY = Pattern.compile("bank|\\bpay|pay\\b|paisa|paytm|phonepe|\\bupi\\b|bhim|wallet|\\bcred\\b|zerodha|\\bkite\\b|groww|upstox|broker|trading|coin|crypto|binance"
        + "|authenticator|password|keepass|bitwarden|1password|lastpass|dashlane|digilocker|aadhaar", Pattern.CASE_INSENSITIVE);
    private static final int MOST = 260;

    private static final Handler LATER = new Handler(Looper.getMainLooper());
    private static final Runnable OFF = Touch::giveBack;
    private static final String RIGHT = "android.permission.WRITE_SECURE_SETTINGS";
    private static int working; // orders under way

    @Override protected void onServiceConnected() { now = this; Ears.update(); giveBackIn(5000); } // after Android ended the app, this is what brings it back
    @Override public boolean onUnbind(Intent i) { if (now == this) now = null; return super.onUnbind(i); }
    @Override public void onDestroy() { if (now == this) now = null; super.onDestroy(); }

    /** It follows nothing. But if a payment app opens while it is still on, it goes at once. */
    @Override public void onAccessibilityEvent(AccessibilityEvent e) {
        if (borrows() && e.getPackageName() != null && secret(e.getPackageName().toString())) off();
    }
    @Override public void onInterrupt() { }

    // -- on only while it works ----------------------------------------------------------------------------------

    /** Whether ARCON may switch its hands on and off itself. */
    static boolean borrows() { return App.app.checkSelfPermission(RIGHT) == PackageManager.PERMISSION_GRANTED; }

    static boolean allowed() { return borrows() || listed(); }

    /** The other apps' entries stay as they are. */
    private static void list(boolean on) {
        android.content.ContentResolver all = App.app.getContentResolver();
        String was = Settings.Secure.getString(all, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        ComponentName us = new ComponentName(App.app, Touch.class);
        StringBuilder then = new StringBuilder();
        for (String one : (was == null ? "" : was).split(":")) if (!one.isEmpty() && !us.equals(ComponentName.unflattenFromString(one))) then.append(then.length() == 0 ? "" : ":").append(one);
        if (on) then.append(then.length() == 0 ? "" : ":").append(us.flattenToString());
        Settings.Secure.putString(all, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES, then.toString());
        if (on) Settings.Secure.putInt(all, Settings.Secure.ACCESSIBILITY_ENABLED, 1);
        else if (then.length() == 0) Settings.Secure.putInt(all, Settings.Secure.ACCESSIBILITY_ENABLED, 0);
    }

    private static void giveBackIn(long ms) {
        LATER.removeCallbacks(OFF);
        if (borrows()) LATER.postDelayed(OFF, ms);
    }

    private static synchronized void giveBack() { if (working > 0) giveBackIn(2000); else off(); }

    private static void off() {
        LATER.removeCallbacks(OFF);
        if (!borrows()) return;
        try {
            Touch t = now;
            now = null;
            seen = new ArrayList<>();
            if (t != null) t.disableSelf();
            if (listed()) list(false);
            android.util.Log.i("ARCON", "Screen access is off again");
        } catch (RuntimeException e) { android.util.Log.w("ARCON", "Could not switch the screen access off: " + e.getMessage()); }
    }

    /** At the start of the app: nothing stays on from before. */
    static void atStart() { if (borrows() && listed()) giveBackIn(5000); }

    private static synchronized void begin() { working++; LATER.removeCallbacks(OFF); }
    private static synchronized void end(long ms) { working--; giveBackIn(ms); }

    private static boolean listed() {
        String all = Settings.Secure.getString(App.app.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        if (all == null) return false;
        ComponentName us = new ComponentName(App.app, Touch.class);
        for (String one : all.split(":")) if (us.equals(ComponentName.unflattenFromString(one))) return true;
        return false;
    }

    /** Just switched on, or the app was updated: it takes a moment. */
    private static Touch ready() {
        if (now == null && borrows()) {
            if (listed()) { list(false); rest(200); } // it is in the list, but Android let it go
            list(true);
            android.util.Log.i("ARCON", "Screen access is on for an order");
            for (int i = 0; i < 40 && now == null; i++) rest(100);
        }
        for (int i = 0; i < 25 && now == null; i++) rest(100);
        if (now == null) throw new IllegalStateException("the phone has not given ARCON its hands yet");
        return now;
    }

    private static void rest(long ms) { SystemClock.sleep(ms); }
    private static boolean locked() { return App.app.getSystemService(KeyguardManager.class).isKeyguardLocked(); }
    private static JSONObject say(String what) throws JSONException { return new JSONObject().put(what, true); }

    @SuppressLint("WakelockTimeout") @SuppressWarnings("deprecation")
    private static void wake() {
        PowerManager power = App.app.getSystemService(PowerManager.class);
        if (power.isInteractive()) return;
        power.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP, "arcon:hands").acquire(8000);
        rest(400);
    }

    // -- the control centre ------------------------------------------------------------------------------------

    /** Presses a switch in the control centre until it is as wanted. What was in the way, or "": none (there is no such switch), locked, stuck. */
    static String tile(String[] names, Switches.Now state, boolean on) {
        begin();
        try { return tileNow(names, state, on); } finally { end(3000); }
    }

    /** With a payment app in front ARCON does nothing at all, and lets go at once. */
    private boolean paying() {
        if (!borrows() || locked()) return false;
        AccessibilityNodeInfo root = front();
        if (root == null || !secret(String.valueOf(root.getPackageName()))) return false;
        off();
        return true;
    }

    private static String tileNow(String[] names, Switches.Now state, boolean on) {
        Touch t = ready();
        if (t.paying()) return "secret";
        wake();
        t.performGlobalAction(GLOBAL_ACTION_QUICK_SETTINGS);
        boolean pressed = false;
        try {
            for (int page = 0; page < 6; page++) {
                List<AccessibilityNodeInfo> found = new ArrayList<>();
                for (long end = SystemClock.elapsedRealtime() + (page == 0 ? 2500 : 700); found.isEmpty() && SystemClock.elapsedRealtime() < end; ) { rest(120); found = t.tiles(names); }
                if (!found.isEmpty()) rest(250); // while the panel still moves, a press can get lost
                for (int i = 0; i < Math.min(2, found.size()); i++) {
                    AccessibilityNodeInfo one = found.get(i);
                    one.refresh();
                    if (!one.performAction(AccessibilityNodeInfo.ACTION_CLICK) && !t.tap(one)) continue;
                    pressed = true;
                    if (Switches.becomes(state, on, 4500)) return "";
                }
                if (pressed || !t.further()) break;
            }
            return locked() ? "locked" : pressed ? "stuck" : "none";
        } finally {
            t.performGlobalAction(GLOBAL_ACTION_DISMISS_NOTIFICATION_SHADE);
        }
    }

    private static String plain(CharSequence s) { return s == null ? "" : s.toString().toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]+", " ").trim(); }

    /** The switches with this name, the likeliest first: what is itself a switch, before a word that lies on something to press. */
    private List<AccessibilityNodeInfo> tiles(String[] names) {
        List<AccessibilityNodeInfo> best = new ArrayList<>(), more = new ArrayList<>();
        for (AccessibilityWindowInfo w : getWindows()) {
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || !String.valueOf(root.getPackageName()).matches("com\\.android\\.systemui|miui\\.systemui.*")) continue;
            for (AccessibilityNodeInfo n : inside(root, 1500)) {
                if (!n.isVisibleToUser()) continue;
                String text = plain(n.getText()), about = plain(n.getContentDescription());
                boolean fits = false;
                for (String name : names) { String p = plain(name); fits |= text.equals(p) || about.equals(p) || about.matches(Pattern.quote(p) + "( .*)?( )?(on|off|enabled|disabled|activated|connected|not connected|unavailable)?.*") && about.length() < p.length() + 40; }
                if (!fits) continue;
                AccessibilityNodeInfo use = usable(n, 3);
                if (use == null) continue;
                if (use.equals(n) && (n.isCheckable() || !about.isEmpty())) best.add(use); else if (!best.contains(use) && !more.contains(use)) more.add(use);
            }
        }
        for (AccessibilityNodeInfo m : more) if (!best.contains(m)) best.add(m);
        return best;
    }

    /** The next page of the control centre. */
    private boolean further() {
        for (AccessibilityWindowInfo w : getWindows()) {
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null || !String.valueOf(root.getPackageName()).contains("systemui")) continue;
            for (AccessibilityNodeInfo n : inside(root, 1500)) if (n.isScrollable() && n.isVisibleToUser() && n.performAction(AccessibilityNodeInfo.ACTION_SCROLL_FORWARD)) { rest(450); return true; }
        }
        return false;
    }

    // -- going through a window --------------------------------------------------------------------------------

    private static List<AccessibilityNodeInfo> inside(AccessibilityNodeInfo root, int most) {
        List<AccessibilityNodeInfo> all = new ArrayList<>();
        ArrayDeque<AccessibilityNodeInfo> next = new ArrayDeque<>();
        next.add(root);
        while (!next.isEmpty() && all.size() < most) {
            AccessibilityNodeInfo n = next.pollFirst();
            all.add(n);
            for (int i = n.getChildCount() - 1; i >= 0; i--) { AccessibilityNodeInfo c = n.getChild(i); if (c != null) next.addFirst(c); } // in the order in which one reads
        }
        return all;
    }

    /** This, or what it lies on, if that can be pressed. */
    private static AccessibilityNodeInfo usable(AccessibilityNodeInfo n, int up) {
        for (int i = 0; n != null && i <= up; i++, n = n.getParent()) if (n.isClickable() && n.isEnabled()) return n;
        return null;
    }

    private static String words(CharSequence... all) {
        for (CharSequence s : all) if (s != null && s.toString().trim().length() > 0) return s.toString().trim().replaceAll("\\s+", " ");
        return "";
    }

    /** What is written on it, or on what lies in it. */
    private static String name(AccessibilityNodeInfo n) {
        String own = words(n.getText(), n.getContentDescription());
        if (own.isEmpty() && n.isEditable()) own = words(n.getHintText());
        if (!own.isEmpty() || n.isEditable()) return own;
        StringBuilder all = new StringBuilder();
        for (AccessibilityNodeInfo c : inside(n, 25)) {
            String s = c == n || c.isPassword() ? "" : words(c.getText(), c.getContentDescription());
            if (!s.isEmpty() && all.indexOf(s) < 0) all.append(all.length() == 0 ? "" : ", ").append(s);
            if (all.length() > 120) break;
        }
        return all.toString();
    }

    private static String kind(AccessibilityNodeInfo n) {
        String c = String.valueOf(n.getClassName());
        if (n.isEditable()) return "box";
        if (n.isCheckable()) return c.endsWith("CheckBox") ? "check" : c.endsWith("RadioButton") ? "option" : "switch";
        if (n.getCollectionItemInfo() != null) return "item";
        if (c.contains("Tab")) return "tab";
        if (c.endsWith("ImageButton") || c.endsWith("ImageView")) return "icon";
        return n.isClickable() || n.isLongClickable() ? "button" : "text";
    }

    /** ARCON's own window makes room, or it would only see itself. */
    private static void aside() {
        if (Hud.now == null) return;
        Page.aside();
        for (int i = 0; i < 20 && Hud.now != null; i++) rest(80);
        rest(350);
    }

    /** The app in front of the user. */
    private AccessibilityNodeInfo front() {
        for (int patience = 0; patience < 8; patience++) {
            AccessibilityNodeInfo behind = null;
            for (AccessibilityWindowInfo w : getWindows()) { // from the top down
                if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
                AccessibilityNodeInfo root = w.getRoot();
                if (root == null || App.app.getPackageName().contentEquals(String.valueOf(root.getPackageName()))) continue;
                if (w.isActive() || w.isFocused()) return root;
                if (behind == null) behind = root;
            }
            if (behind != null) return behind;
            rest(200);
        }
        return null;
    }

    private static String called(String app) {
        PackageManager all = App.app.getPackageManager();
        try { return String.valueOf(all.getApplicationLabel(all.getApplicationInfo(app, 0))); } catch (PackageManager.NameNotFoundException e) { return app; }
    }

    private static boolean secret(String app) { return MONEY.matcher(called(app)).find() || MONEY.matcher(app).find(); }

    // -- orders --------------------------------------------------------------------------------------------------

    /** do: look, press, type, enter, scroll, back, home, recents, lock, shot, notices, close, close_all. */
    static JSONObject order(JSONObject o) throws JSONException {
        if (!allowed()) return Does.need("hands");
        String what = o.optString("do");
        begin(); // after a look the user may say "press the third one", and the numbers are only good while it stays on
        try { return orderNow(o, what); } finally { end(what.equals("look") || what.equals("press") || what.equals("type") || what.equals("scroll") ? 45_000 : 3000); }
    }

    private static JSONObject orderNow(JSONObject o, String what) throws JSONException {
        Touch t = ready();
        if (t.paying()) return say("secret");
        if (what.equals("lock")) return new JSONObject().put("done", t.performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN));
        if (locked()) return say("locked");
        switch (what) {
            case "look": return t.look();
            case "press": return t.press(o.getInt("id"), o.optString("how"));
            case "type": return t.type(o);
            case "enter": { AccessibilityNodeInfo box = t.box(-1); return new JSONObject().put("done", box != null && box.performAction(AccessibilityAction.ACTION_IME_ENTER.getId())); }
            case "scroll": return t.scroll(o.optString("way", "down"));
            case "back": case "recents": case "notices": case "shot": {
                aside();
                return new JSONObject().put("done", t.performGlobalAction(what.equals("back") ? GLOBAL_ACTION_BACK : what.equals("recents") ? GLOBAL_ACTION_RECENTS
                    : what.equals("shot") ? GLOBAL_ACTION_TAKE_SCREENSHOT : GLOBAL_ACTION_NOTIFICATIONS));
            }
            case "close": return t.close(o.getJSONArray("names"));
            case "close_all": return t.closeAll();
            default: return new JSONObject().put("error", "unknown");
        }
    }

    /** What can be read and pressed, in the order in which one reads. The numbers are good for the next minute. */
    private JSONObject look() throws JSONException {
        aside();
        AccessibilityNodeInfo root = front();
        if (root == null) return say("nothing");
        String app = String.valueOf(root.getPackageName());
        JSONObject out = new JSONObject().put("app", called(app)).put("in", app);
        if (secret(app)) return out.put("secret", true);
        Rect screen = new Rect();
        root.getBoundsInScreen(screen);
        out.put("size", new JSONArray().put(screen.width()).put(screen.height()));
        List<AccessibilityNodeInfo> found = new ArrayList<>();
        JSONArray things = new JSONArray();
        List<AccessibilityNodeInfo> all = inside(root, 2500);
        for (AccessibilityNodeInfo n : all) {
            if (n.isPassword()) { out.put("password", true); continue; }
            if (!n.isVisibleToUser() || found.size() >= MOST) continue;
            boolean use = n.isEditable() || n.isCheckable() || n.isClickable() && n.isEnabled();
            String name = use ? name(n) : words(n.getText(), n.getContentDescription());
            if (name.isEmpty() && !n.isEditable()) continue;
            Rect r = new Rect();
            n.getBoundsInScreen(r);
            if (r.width() < 4 || r.height() < 4) continue;
            JSONObject one = new JSONObject().put("n", name.length() > 400 ? name.substring(0, 400) : name).put("k", kind(n)).put("b", new JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom));
            if (n.isCheckable()) one.put("on", n.isChecked());
            if (n.isFocused() && n.isEditable()) one.put("here", true);
            if (n.isEditable() && !words(n.getHintText()).isEmpty()) one.put("hint", words(n.getHintText()));
            if (use) one.put("use", true);
            things.put(one);
            found.add(n);
        }
        seen = found;
        seenAt = SystemClock.elapsedRealtime();
        return out.put("things", things);
    }

    private AccessibilityNodeInfo seen(int id) {
        if (id < 0 || id >= seen.size() || SystemClock.elapsedRealtime() - seenAt > 120_000) return null;
        AccessibilityNodeInfo n = seen.get(id);
        return n.refresh() ? n : null;
    }

    private JSONObject press(int id, String how) throws JSONException {
        AccessibilityNodeInfo n = seen(id);
        if (n == null) return say("gone");
        if (secret(String.valueOf(n.getPackageName()))) return say("secret");
        boolean was = n.isChecked(), check = n.isCheckable();
        AccessibilityNodeInfo use = usable(n, 6);
        boolean done;
        if (how.equals("long")) done = (use != null ? use : n).performAction(AccessibilityNodeInfo.ACTION_LONG_CLICK) || hold(n, 700);
        else if (n.isEditable()) done = n.performAction(AccessibilityNodeInfo.ACTION_FOCUS) | n.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        else done = use != null && use.performAction(AccessibilityNodeInfo.ACTION_CLICK) || tap(n);
        rest(600);
        JSONObject out = new JSONObject().put("done", done).put("typing", n.isEditable());
        if (check && n.refresh()) out.put("on", n.isChecked()).put("changed", n.isChecked() != was);
        AccessibilityNodeInfo after = front();
        return after == null ? out : out.put("app", called(String.valueOf(after.getPackageName())));
    }

    /** The text field with this number, or the one with the cursor, or the only one there is. */
    private AccessibilityNodeInfo box(int id) {
        if (id >= 0) return seen(id);
        AccessibilityNodeInfo at = findFocus(AccessibilityNodeInfo.FOCUS_INPUT), root = at != null && at.isEditable() ? null : front();
        if (root == null) return at;
        List<AccessibilityNodeInfo> all = new ArrayList<>();
        for (AccessibilityNodeInfo n : inside(root, 2500)) if (n.isEditable() && n.isVisibleToUser()) all.add(n);
        return all.isEmpty() ? null : all.get(all.size() - 1); // in a chat the one to write in is at the bottom
    }

    /** text; more: after what is there already; clear: take away what is there. */
    private JSONObject type(JSONObject o) throws JSONException {
        aside();
        AccessibilityNodeInfo n = box(o.optInt("id", -1));
        if (n == null || !n.isEditable()) return say("none");
        if (n.isPassword()) return say("password");
        if (secret(String.valueOf(n.getPackageName()))) return say("secret");
        n.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
        String before = n.isShowingHintText() ? "" : words(n.getText()), text = o.optString("text");
        if (o.optBoolean("more") && !before.isEmpty()) text = before + (text.matches("^[,.!?;:].*") ? "" : " ") + text;
        Bundle b = new Bundle();
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        boolean done = n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
        return new JSONObject().put("done", done).put("before", before).put("app", called(String.valueOf(n.getPackageName())));
    }

    private JSONObject scroll(String way) throws JSONException {
        aside();
        AccessibilityNodeInfo root = front(), best = null;
        if (root == null) return say("nothing");
        boolean on = way.equals("down") || way.equals("right");
        long most = 0;
        Rect r = new Rect();
        for (AccessibilityNodeInfo n : inside(root, 2500)) {
            if (!n.isScrollable() || !n.isVisibleToUser()) continue;
            n.getBoundsInScreen(r);
            long size = (long) r.width() * r.height();
            if (size > most) { most = size; best = n; }
        }
        if (best != null && !way.equals("left") && !way.equals("right") && best.performAction(on ? AccessibilityNodeInfo.ACTION_SCROLL_FORWARD : AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD)) return say("done");
        (best != null ? best : root).getBoundsInScreen(r);
        float x = r.exactCenterX(), y = r.exactCenterY(), dx = r.width() * 0.33f, dy = r.height() * 0.28f;
        return new JSONObject().put("done", way.equals("down") ? swipe(x, y + dy, x, y - dy, 260) : way.equals("up") ? swipe(x, y - dy, x, y + dy, 260)
            : way.equals("right") ? swipe(x + dx, y, x - dx, y, 220) : swipe(x - dx, y, x + dx, y, 220));
    }

    // -- closing apps: the list of recent apps does it --------------------------------------------------------

    private AccessibilityNodeInfo recent(String name) {
        String p = plain(name);
        for (AccessibilityWindowInfo w : getWindows()) {
            AccessibilityNodeInfo root = w.getRoot();
            if (root == null) continue;
            for (AccessibilityNodeInfo n : inside(root, 1500)) {
                String about = plain(n.getContentDescription()), text = plain(n.getText());
                if (n.isVisibleToUser() && (about.equals(p) || text.equals(p) || about.startsWith(p + " ") && about.length() < p.length() + 25)) return n;
            }
        }
        return null;
    }

    private JSONObject close(JSONArray names) throws JSONException {
        aside();
        JSONArray closed = new JSONArray(), not = new JSONArray();
        performGlobalAction(GLOBAL_ACTION_RECENTS);
        rest(900);
        for (int i = 0; i < names.length(); i++) {
            String name = names.getString(i);
            AccessibilityNodeInfo n = recent(name);
            for (int page = 0; n == null && page < 4 && list(); page++) n = recent(name);
            if (n == null) { not.put(name); continue; }
            AccessibilityNodeInfo card = n;
            for (int up = 0; up < 3 && !card.getActionList().contains(AccessibilityAction.ACTION_DISMISS) && card.getParent() != null && !card.getParent().isScrollable(); up++) card = card.getParent();
            Rect r = new Rect();
            card.getBoundsInScreen(r);
            if (!card.performAction(AccessibilityNodeInfo.ACTION_DISMISS)) swipe(r.exactCenterX(), r.exactCenterY(), r.exactCenterX() < getResources().getDisplayMetrics().widthPixels / 2f ? 5 : getResources().getDisplayMetrics().widthPixels - 5, r.exactCenterY(), 160);
            rest(700);
            if (recent(name) != null) { swipe(r.exactCenterX(), r.exactCenterY(), r.exactCenterX(), 10, 160); rest(700); }
            if (recent(name) != null) not.put(name); else closed.put(name);
        }
        performGlobalAction(GLOBAL_ACTION_HOME);
        return new JSONObject().put("closed", closed).put("not", not);
    }

    private boolean list() {
        AccessibilityNodeInfo root = front();
        if (root != null) for (AccessibilityNodeInfo n : inside(root, 1500)) if (n.isScrollable() && n.performAction(AccessibilityNodeInfo.ACTION_SCROLL_FORWARD)) { rest(500); return true; }
        return false;
    }

    private JSONObject closeAll() throws JSONException {
        aside();
        performGlobalAction(GLOBAL_ACTION_RECENTS);
        for (int i = 0; i < 8; i++) {
            rest(250);
            for (AccessibilityWindowInfo w : getWindows()) {
                AccessibilityNodeInfo root = w.getRoot();
                if (root == null) continue;
                for (AccessibilityNodeInfo n : inside(root, 1500)) {
                    String s = plain(words(n.getContentDescription(), n.getText())) + " " + String.valueOf(n.getViewIdResourceName()).toLowerCase(Locale.ROOT);
                    if (n.isVisibleToUser() && s.matches(".*(clear all|close all|clean up|clearanim).*") && (usable(n, 2) != null ? usable(n, 2).performAction(AccessibilityNodeInfo.ACTION_CLICK) : tap(n))) {
                        rest(900);
                        performGlobalAction(GLOBAL_ACTION_HOME);
                        return say("done");
                    }
                }
            }
        }
        performGlobalAction(GLOBAL_ACTION_HOME);
        return new JSONObject().put("done", false);
    }

    // -- a finger on the glass ----------------------------------------------------------------------------------

    private boolean tap(AccessibilityNodeInfo n) { return hold(n, 60); }

    private boolean hold(AccessibilityNodeInfo n, long ms) {
        Rect r = new Rect();
        n.getBoundsInScreen(r);
        return !r.isEmpty() && swipe(r.exactCenterX(), r.exactCenterY(), r.exactCenterX(), r.exactCenterY(), ms);
    }

    private boolean swipe(float x, float y, float x2, float y2, long ms) {
        Path p = new Path();
        p.moveTo(Math.max(0, x), Math.max(0, y));
        p.lineTo(Math.max(0, x2), Math.max(0, y2));
        boolean[] end = new boolean[2];
        Object wait = new Object();
        boolean sent = dispatchGesture(new GestureDescription.Builder().addStroke(new GestureDescription.StrokeDescription(p, 0, ms)).build(), new GestureResultCallback() {
            @Override public void onCompleted(GestureDescription g) { synchronized (wait) { end[0] = end[1] = true; wait.notifyAll(); } }
            @Override public void onCancelled(GestureDescription g) { synchronized (wait) { end[0] = true; wait.notifyAll(); } }
        }, new Handler(Looper.getMainLooper()));
        if (!sent) return false;
        synchronized (wait) {
            try { if (!end[0]) wait.wait(ms + 1500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }
        return end[1];
    }
}
