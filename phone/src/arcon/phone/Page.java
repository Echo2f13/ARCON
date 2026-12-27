package arcon.phone;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.AppOpsManager;
import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.role.RoleManager;
import android.content.Context;
import android.content.Intent;
import android.content.MutableContextWrapper;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.hardware.display.DisplayManager;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.Settings;
import android.util.Log;
import android.view.Display;
import android.view.DisplayCutout;
import android.view.Gravity;
import android.view.RoundedCorner;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * ARCON's page, of which there is only one. It lives in the big window (Hud.java) while the user talks to ARCON, and in a
 * small one round the camera while ARCON works. Its files are in the app; only /api/ goes over the network, to the home server.
 */
final class Page {
    private static final Map<String, String> KINDS = Map.of("html", "text/html", "js", "text/javascript", "css", "text/css", "woff2", "font/woff2");
    @SuppressLint("StaticFieldLeak") private static Page one;
    static boolean test; // set by the tests over USB: a chat of its own

    final WebView web;
    private final MutableContextWrapper around = new MutableContextWrapper(App.app);
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Context screen;
    private final WindowManager windows;
    private final List<String> waiting = new ArrayList<>();
    private final String host = App.app.getString(R.string.home);
    private boolean ready, small;
    private int calls;

    static Page of(Context c) { return one == null ? one = new Page() : one; }
    static boolean there() { return one != null; }

    /** ARCON itself is about to open something, so its window goes, but it speaks on. */
    static void leaving() { new Handler(Looper.getMainLooper()).post(() -> { if (one != null && Hud.now != null && !Hud.now.asking) one.js("arcon.leaving()"); }); }

    /** ARCON has to see or press what lies behind its window. It speaks on. */
    static void aside() { new Handler(Looper.getMainLooper()).post(() -> { if (one != null && Hud.now != null) one.js("arcon.leave(true)"); }); }

    /** The user has unlocked the phone. */
    static void unlocked() { if (one != null) one.js("arcon.unlocked()"); }

    /** ARCON was asked for something that the user has to allow first (Does.java): open the phone's own page for it. */
    static void allow(String what) { new Handler(Looper.getMainLooper()).post(() -> { if (one != null && Hud.now != null) one.ask(what); else { go(Does.page(what)); if (one != null) one.js("arcon.outside(false)"); } }); }

    @SuppressLint("SetJavaScriptEnabled")
    private Page() {
        Display d = App.app.getSystemService(DisplayManager.class).getDisplay(Display.DEFAULT_DISPLAY);
        screen = App.app.createWindowContext(d, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, null);
        windows = screen.getSystemService(WindowManager.class);
        web = new WebView(around);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);
        web.setBackgroundColor(Color.TRANSPARENT);
        web.setOverScrollMode(WebView.OVER_SCROLL_NEVER);
        web.setLongClickable(true);
        web.addJavascriptInterface(new Bridge(), "phone");
        web.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) { return serve(r.getUrl()); }
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) { browse(r.getUrl().toString()); return true; }
            @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) { // the phone needed the memory
                Page gone = one;
                one = null;
                gone.remove();
                gone.web.destroy();
                if (Hud.now != null) Hud.now.finish();
                Ears.busy(false);
                Ears.free();
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest r) {
                boolean ours = host.equals(r.getOrigin().getHost()) && allowed(Manifest.permission.RECORD_AUDIO);
                if (ours) r.grant(new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE}); else r.deny();
            }
            @Override public boolean onConsoleMessage(ConsoleMessage m) {
                Log.i("ARCON", m.message() + " (" + m.lineNumber() + ")");
                return true;
            }
        });
        web.loadUrl("https://" + host + "/phone-app/index.html" + (test ? "?test" : ""));
    }

    /** The page's own files come from the app. ARCON's answers come from home. Nothing else is loaded. */
    private WebResourceResponse serve(Uri u) {
        String path = u.getPath() == null ? "" : u.getPath();
        if (host.equals(u.getHost()) && path.startsWith("/api/")) return null;
        String name = path.substring(path.lastIndexOf('/') + 1), kind = KINDS.get(name.substring(name.lastIndexOf('.') + 1));
        if (host.equals(u.getHost()) && path.startsWith("/phone-app/") && kind != null) {
            try {
                File newer = new File(App.app.getExternalFilesDir(null), "ui/" + name); // in tests: a page that is not in the app yet
                InputStream in = test && newer.exists() ? new FileInputStream(newer) : App.app.getAssets().open("ui/" + name);
                return new WebResourceResponse(kind, "utf-8", 200, "OK", Map.of("Cache-Control", "no-store"), in);
            } catch (IOException e) { /* not there */ }
        }
        return new WebResourceResponse("text/plain", "utf-8", 404, "Not here", Map.of(), new ByteArrayInputStream(new byte[0]));
    }

    // -- from the phone to the page ------------------------------------------------------------------------

    void js(String code) {
        if (ready) web.evaluateJavascript(code, null); else if (!code.startsWith("arcon.hidden")) waiting.add(code);
    }

    /** The user calls. Until the page knows, it must not go away again. */
    void call(String code) {
        if (code.startsWith("arcon.open")) Others.opens();
        calls++;
        if (ready) web.evaluateJavascript(code, v -> calls--); else waiting.add(code);
    }

    // -- where it is shown -----------------------------------------------------------------------------------

    private void remove() {
        if (small) windows.removeViewImmediate(web);
        else if (web.getParent() != null) ((ViewGroup) web.getParent()).removeView(web);
        small = false;
    }

    void attach(Hud hud) {
        if (web.getParent() == hud.home) return;
        remove();
        around.setBaseContext(hud);
        web.onResume();
        hud.home.addView(web, new ViewGroup.LayoutParams(-1, -1));
        web.requestFocus();
    }

    void detach(Hud hud) {
        if (web.getParent() != hud.home) return;
        remove();
        around.setBaseContext(App.app);
    }

    void place(String where, int w, int h) {
        if (calls > 0 && !where.equals("big")) return;
        Hud hud = Hud.now;
        if (where.equals("big")) {
            if (hud == null || hud.isFinishing()) App.app.startActivity(Hud.intent(App.app, "page")); else attach(hud);
            return;
        }
        if (where.equals("gone") || !over()) {
            remove();
            around.setBaseContext(App.app);
            web.onPause();
        } else around(where.equals("card"), px(w), px(h));
        if (hud != null) { hud.finish(); hud.overridePendingTransition(0, 0); }
    }

    /** A small window round the camera. It is only as large as what it shows: the rest of the screen belongs to the user. */
    private void around(boolean wide, int w, int h) {
        Rect all = windows.getMaximumWindowMetrics().getBounds();
        if (wide || w > all.width()) w = all.width();
        WindowManager.LayoutParams p = new WindowManager.LayoutParams(w, h, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
                | WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED, PixelFormat.TRANSLUCENT);
        p.gravity = Gravity.TOP | Gravity.LEFT;
        p.x = Math.max(0, Math.min(all.width() - w, Math.round(camera().exactCenterX() - w / 2f)));
        p.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
        p.setFitInsetsTypes(0);
        p.setTitle("ARCON");
        p.windowAnimations = 0;
        if (small) { windows.updateViewLayout(web, p); return; }
        remove();
        around.setBaseContext(screen);
        web.onResume();
        windows.addView(web, p);
        small = true;
    }

    private Rect camera() {
        DisplayCutout cut = windows.getMaximumWindowMetrics().getWindowInsets().getDisplayCutout();
        Rect all = windows.getMaximumWindowMetrics().getBounds();
        if (cut != null && !cut.getBoundingRectTop().isEmpty()) {
            Rect r = new Rect(cut.getBoundingRectTop());
            // many phones give the strip from the edge of the screen down to the camera: the camera is the round end of it
            if (r.height() > r.width()) r.top = r.bottom - r.width();
            return r;
        }
        return new Rect(all.width() / 2 - px(12), px(16), all.width() / 2 + px(12), px(40));
    }

    private float density() { return screen.getResources().getDisplayMetrics().density; }
    private int px(float dp) { return Math.round(dp * density()); }

    // -- what the user allowed -------------------------------------------------------------------------------

    static boolean allowed(String what) { return App.app.checkSelfPermission(what) == PackageManager.PERMISSION_GRANTED; }

    private boolean over() {
        return Settings.canDrawOverlays(App.app) && screen.getResources().getConfiguration().orientation == Configuration.ORIENTATION_PORTRAIT;
    }

    static boolean assistant() { return App.app.getSystemService(RoleManager.class).isRoleHeld(RoleManager.ROLE_ASSISTANT); }

    /** Xiaomi's own permissions: a window from the background (10021), and on the lock screen (10020). */
    private static boolean popup() { return theirs(10021, 10020); }
    private static boolean theirs(int... all) {
        try {
            AppOpsManager ops = App.app.getSystemService(AppOpsManager.class);
            java.lang.reflect.Method check = AppOpsManager.class.getMethod("checkOpNoThrow", int.class, int.class, String.class);
            for (int op : all) if ((int) check.invoke(ops, op, android.os.Process.myUid(), App.app.getPackageName()) != AppOpsManager.MODE_ALLOWED) return false;
            return true;
        } catch (ReflectiveOperationException | RuntimeException e) { return true; } // not a phone of theirs, or they changed it
    }

    @SuppressWarnings("deprecation")
    private static boolean vpn() {
        ConnectivityManager net = App.app.getSystemService(ConnectivityManager.class);
        for (Network n : net.getAllNetworks()) {
            NetworkCapabilities c = net.getNetworkCapabilities(n);
            if (c != null && c.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return true;
        }
        return false;
    }

    static void browse(String url) {
        Uri u = Uri.parse(url);
        if (!List.of("https", "http", "obsidian").contains(String.valueOf(u.getScheme()))) return;
        go(new Intent(Intent.ACTION_VIEW, u));
    }

    private static boolean go(Intent i) {
        try { App.app.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); return true; } catch (RuntimeException e) { Log.w("ARCON", "Could not open: " + e.getMessage()); return false; }
    }

    private void ask(String what) {
        Hud hud = Hud.now;
        if (hud == null) return;
        Uri us = Uri.parse("package:" + App.app.getPackageName());
        switch (what) {
            case "mic": permission(hud, Manifest.permission.RECORD_AUDIO); return;
            case "notes": permission(hud, Manifest.permission.POST_NOTIFICATIONS); return;
            case "contacts": permission(hud, Manifest.permission.READ_CONTACTS); return;
            case "tailscale": go(App.app.getPackageManager().getLaunchIntentForPackage("com.tailscale.ipn")); return;
        }
        hud.asking = true;
        switch (what) {
            case "over": go(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, us)); break;
            case "assistant": if (!go(new Intent(Settings.ACTION_VOICE_INPUT_SETTINGS))) go(new Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS)); break;
            case "light": case "quiet": case "notices": case "hands": if (!go(Does.page(what))) go(Does.page("")); break;
            case "battery": go(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, us)); break;
            case "xiaomi": if (!go(new Intent("miui.intent.action.APP_PERM_EDITOR").putExtra("extra_pkgname", App.app.getPackageName()))) go(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, us)); break;
            case "starts": if (!go(new Intent().setClassName("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity"))) go(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, us)); break;
            default: hud.asking = false;
        }
        if (hud.asking) js("arcon.outside(true)"); // no call may be on there
    }

    /** The phone's own question. After two refusals it is not asked any more, and only the settings help. */
    private void permission(Hud hud, String what) {
        boolean before = App.kept().getBoolean(what, false);
        if (before && !hud.shouldShowRequestPermissionRationale(what)) {
            hud.asking = true;
            go(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + App.app.getPackageName())));
            js("arcon.outside(true)");
            return;
        }
        App.kept().edit().putBoolean(what, true).apply();
        hud.requestPermissions(new String[] {what}, 1);
    }

    /** What the page may ask (native.ts). These run on a thread of the page. */
    private final class Bridge {
        @JavascriptInterface public void ready() {
            main.post(() -> {
                ready = true;
                for (String code : waiting) web.evaluateJavascript(code, v -> { if (code.startsWith("arcon.open")) calls--; });
                waiting.clear();
            });
        }
        @JavascriptInterface public void place(String where, int w, int h) { main.post(() -> Page.this.place(where, w, h)); }
        @JavascriptInterface public void blur(int dp) { main.post(() -> { if (Hud.now != null) Hud.now.soften(px(dp)); }); }
        @JavascriptInterface public String micLive() { return Ears.handOver(); }
        @JavascriptInterface public String clear() { return Ears.clear(); }
        @JavascriptInterface public void micFree() { Ears.free(); }
        @JavascriptInterface public void busy(boolean on) { main.post(() -> Ears.busy(on)); }
        @JavascriptInterface public void openLink(String url) { main.post(() -> browse(url)); }
        @JavascriptInterface public void byName(boolean on) { main.post(() -> { App.kept().edit().putBoolean("named", on).apply(); Ears.update(); }); }
        @JavascriptInterface public void learn(boolean on) { if (!on) Teach.stop(); else if (allowed(Manifest.permission.RECORD_AUDIO)) Teach.start(); }
        @JavascriptInterface public void ask(String what) { main.post(() -> Page.this.ask(what)); }
        @JavascriptInterface public void unlock() { main.post(() -> { if (Hud.now != null) Hud.now.unlock(); }); }
        @JavascriptInterface public void tick() {
            App.app.getSystemService(Vibrator.class).vibrate(VibrationEffect.createPredefined(VibrationEffect.EFFECT_CLICK));
        }
        @JavascriptInterface public void notify(String text) {
            if (!allowed(Manifest.permission.POST_NOTIFICATIONS)) return;
            App.app.getSystemService(NotificationManager.class).notify(2, new Notification.Builder(App.app, App.NEWS).setSmallIcon(R.drawable.badge).setContentTitle("ARCON").setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text)).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE)
                .setContentIntent(PendingIntent.getActivity(App.app, 2, Hud.intent(App.app, "icon"), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT)).build());
        }
        @JavascriptInterface public String info() {
            Rect cam = camera();
            RoundedCorner round = App.app.getSystemService(DisplayManager.class).getDisplay(Display.DEFAULT_DISPLAY).getRoundedCorner(RoundedCorner.POSITION_TOP_LEFT);
            try {
                return new JSONObject().put("x", cam.exactCenterX() / density()).put("y", cam.exactCenterY() / density()).put("corner", round == null ? 0 : round.getRadius() / density())
                    .put("mic", allowed(Manifest.permission.RECORD_AUDIO)).put("notes", allowed(Manifest.permission.POST_NOTIFICATIONS)).put("over", over()).put("assistant", assistant())
                    .put("battery", App.app.getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(App.app.getPackageName())).put("name", App.named())
                    .put("xiaomi", Build.MANUFACTURER.equalsIgnoreCase("xiaomi")).put("popup", popup()).put("starts", theirs(10008)).put("learned", Name.mine().exists())
                    .put("silent", App.app.getSystemService(AudioManager.class).getRingerMode() != AudioManager.RINGER_MODE_NORMAL).put("vpn", vpn())
                    .put("light", Does.may("light")).put("quiet", Does.may("quiet")).put("notices", Does.may("notices")).put("contacts", Does.may("contacts")).put("hands", Does.may("hands"))
                    .put("locked", App.app.getSystemService(KeyguardManager.class).isKeyguardLocked()).toString();
            } catch (JSONException e) { throw new IllegalStateException(e); }
        }
    }
}
