package arcon.phone;

import android.app.Application;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;

public final class App extends Application {
    static final String WORKING = "working", NEWS = "news";
    static App app;

    @Override public void onCreate() {
        super.onCreate();
        app = this;
        Others.watch();
        Touch.atStart();
        registerReceiver(new BroadcastReceiver() {
            @Override public void onReceive(Context c, Intent i) { Page.unlocked(); }
        }, new IntentFilter(Intent.ACTION_USER_PRESENT));
        NotificationManager all = getSystemService(NotificationManager.class);
        all.createNotificationChannel(new NotificationChannel(WORKING, "While ARCON listens or works", NotificationManager.IMPORTANCE_LOW));
        all.createNotificationChannel(new NotificationChannel(NEWS, "What ARCON has to say", NotificationManager.IMPORTANCE_DEFAULT));
    }

    static SharedPreferences kept() { return app.getSharedPreferences("arcon", Context.MODE_PRIVATE); }
    /** Whether the user wants it to answer to "Hey ARCON". */
    static boolean named() { return kept().getBoolean("named", false); }
}
