package arcon.phone;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Insets;
import android.os.Bundle;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.FrameLayout;

/** The window over everything. What lies behind it goes soft, and the page (Page.java) draws the rest. */
public final class Hud extends Activity {
    static Hud now;
    /** The user is in the phone's settings, which ARCON opened. */
    boolean asking;
    FrameLayout home;
    private float blur;
    private android.animation.ValueAnimator softer;

    static Intent intent(Context c, String why) {
        return new Intent(c, Hud.class).putExtra("why", why).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION);
    }

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        now = this;
        Window w = getWindow();
        w.setDecorFitsSystemWindows(false);
        w.addFlags(WindowManager.LayoutParams.FLAG_BLUR_BEHIND | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        w.getAttributes().setBlurBehindRadius(0);
        home = new FrameLayout(this);
        setContentView(home);
        home.setOnApplyWindowInsetsListener((v, all) -> {
            Insets keys = all.getInsets(WindowInsets.Type.ime());
            Page.of(this).js("arcon.keyboard(" + Math.round(keys.bottom / getResources().getDisplayMetrics().density) + ")");
            return WindowInsets.CONSUMED;
        });
        Page.of(this).attach(this);
        called(getIntent());
    }

    @Override protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        Page.of(this).attach(this);
        called(i);
    }

    private void called(Intent i) {
        String why = i.getStringExtra("why");
        if (why == null) why = Intent.ACTION_MAIN.equals(i.getAction()) ? "icon" : "button";
        if (why.equals("page")) return; // it only needs the window
        Does.quiet(); // they have found the phone
        String open = "arcon.open('" + (why.equals("name") || why.equals("icon") ? why : "button") + "')";
        // Also on the lock screen. There the page tells home that the phone is locked, and home does only what is fine for
        // whoever holds it: a light, music, a timer, the weather. For the rest it asks to unlock (locked.py).
        Page.of(this).call(open);
    }

    /** ARCON needs the phone unlocked for what was asked. App.java hears of it when that is done. */
    void unlock() {
        KeyguardManager lock = getSystemService(KeyguardManager.class);
        if (lock.isKeyguardLocked()) lock.requestDismissKeyguard(this, null); else Page.unlocked();
    }

    @Override protected void onResume() {
        super.onResume();
        if (asking) { asking = false; Page.of(this).js("arcon.refresh()"); }
    }

    @Override protected void onStop() {
        super.onStop();
        if (!asking) Page.of(this).js("arcon.hidden()");
    }

    @Override protected void onDestroy() {
        Page.of(this).detach(this);
        if (now == this) now = null;
        super.onDestroy();
    }

    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() { Page.of(this).js("arcon.back()"); }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] results) { Page.of(this).js("arcon.refresh()"); }

    /** Lets what is behind go soft, or clear again. */
    void soften(int px) {
        if (softer != null) softer.cancel();
        softer = android.animation.ValueAnimator.ofFloat(blur, px).setDuration(420);
        softer.addUpdateListener(a -> {
            blur = (float) a.getAnimatedValue();
            WindowManager.LayoutParams p = getWindow().getAttributes();
            if (p.getBlurBehindRadius() == Math.round(blur)) return;
            p.setBlurBehindRadius(Math.round(blur));
            getWindow().setAttributes(p);
        });
        softer.start();
    }
}
