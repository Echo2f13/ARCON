package arcon.phone;

import android.content.ComponentName;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

/**
 * Lets ARCON see what plays and what came in, if the user switches that on in the phone's settings. It keeps nothing and tells
 * nobody by itself: ARCON looks only when it is asked (Does.java).
 */
public final class Notes extends NotificationListenerService {
    private static volatile Notes now;

    @Override public void onListenerConnected() { now = this; Ears.update(); }
    @Override public void onListenerDisconnected() { now = null; }

    /** What the user would see if they pulled down the bar. */
    static StatusBarNotification[] shown() {
        Notes n = now;
        if (n == null) { // just switched on, or the app was updated
            requestRebind(new ComponentName(App.app, Notes.class));
            for (int i = 0; i < 15 && (n = now) == null; i++) android.os.SystemClock.sleep(100);
        }
        StatusBarNotification[] all = n == null ? null : n.getActiveNotifications();
        if (all == null) throw new IllegalStateException("the phone does not show its notifications yet");
        return all;
    }

    static void clear(String[] keys) {
        Notes n = now;
        if (n != null && keys.length > 0) n.cancelNotifications(keys);
    }
}
