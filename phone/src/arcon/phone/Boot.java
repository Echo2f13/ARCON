package arcon.phone;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** After a restart of the phone. As the phone's assistant ARCON listens again by itself; otherwise Android wants a tap first. */
public final class Boot extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        if (!Ears.wanted() || Page.assistant() || !Page.allowed(Manifest.permission.POST_NOTIFICATIONS)) return;
        PendingIntent open = PendingIntent.getActivity(c, 3, Hud.intent(c, "icon"), PendingIntent.FLAG_IMMUTABLE);
        c.getSystemService(NotificationManager.class).notify(3, new Notification.Builder(c, App.WORKING).setSmallIcon(R.drawable.badge)
            .setContentTitle("Tap so that ARCON hears its name again").setAutoCancel(true).setContentIntent(open).build());
    }
}
