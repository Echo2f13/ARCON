package arcon.phone;

import android.app.UiModeManager;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.res.Configuration;
import android.location.LocationManager;
import android.net.wifi.WifiManager;
import android.nfc.NfcAdapter;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.telephony.TelephonyManager;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * What can be on or off on this phone. What Android lets an app switch is switched directly, which also works while the phone is
 * locked (Wi-Fi and Bluetooth only because the app says it was made for Android 9, see build.py). For the rest Touch.java presses
 * the switch in the control centre. Afterwards the phone is asked how it is now, so ARCON never says "done" about something that
 * did not happen. Flashlight, silent and do not disturb are in Does.java.
 */
final class Switches {
    interface Now { boolean on(); }
    private interface Way { boolean to(boolean on); }

    private static final class One {
        final Now now;
        final Way way; // null: only the control centre can do it
        final String may; // what the user has to allow for the direct way
        final String[] tiles; // what the switch is called in the control centre; none: only the direct way
        One(Now now, Way way, String may, String... tiles) { this.now = now; this.way = way; this.may = may; this.tiles = tiles; }
    }

    private static final Map<String, One> ALL = new LinkedHashMap<>();
    static {
        ALL.put("wifi", new One(() -> wifi().isWifiEnabled(), Switches::wifiTo, "", "Wi-Fi", "WiFi", "WLAN"));
        ALL.put("bluetooth", new One(() -> blue() != null && blue().isEnabled(), Switches::blueTo, "", "Bluetooth"));
        ALL.put("mobile data", new One(() -> the(TelephonyManager.class).isDataEnabled(), null, "", "Mobile data", "Cellular data"));
        ALL.put("airplane mode", new One(() -> global(Settings.Global.AIRPLANE_MODE_ON), null, "", "Airplane mode", "Aeroplane mode", "Flight mode"));
        ALL.put("hotspot", new One(Switches::hotspot, null, "", "Hotspot", "Personal hotspot", "Portable hotspot", "Wi-Fi hotspot"));
        ALL.put("location", new One(() -> the(LocationManager.class).isLocationEnabled(), null, "", "Location", "GPS"));
        ALL.put("dark mode", new One(Switches::dark, null, "", "Dark mode", "Dark theme"));
        ALL.put("reading mode", new One(() -> system("screen_paper_mode_enabled"), null, "", "Reading mode", "Night Light", "Eye comfort"));
        ALL.put("battery saver", new One(() -> the(PowerManager.class).isPowerSaveMode(), null, "", "Battery saver", "Power saver"));
        ALL.put("nfc", new One(() -> nfc() != null && nfc().isEnabled(), null, "", "NFC"));
        ALL.put("auto-rotate", new One(() -> system(Settings.System.ACCELEROMETER_ROTATION), on -> put(Settings.System.ACCELEROMETER_ROTATION, on), "light"));
        ALL.put("automatic brightness", new One(() -> system(Settings.System.SCREEN_BRIGHTNESS_MODE), on -> put(Settings.System.SCREEN_BRIGHTNESS_MODE, on), "light"));
        ALL.put("sync", new One(ContentResolver::getMasterSyncAutomatically, on -> { ContentResolver.setMasterSyncAutomatically(on); return true; }, ""));
    }

    private Switches() {}

    private static <T> T the(Class<T> service) { return App.app.getSystemService(service); }
    private static WifiManager wifi() { return the(WifiManager.class); }
    private static BluetoothAdapter blue() { return the(BluetoothManager.class).getAdapter(); }
    private static NfcAdapter nfc() { return NfcAdapter.getDefaultAdapter(App.app); }
    private static boolean global(String name) { return Settings.Global.getInt(App.app.getContentResolver(), name, 0) != 0; }
    private static boolean system(String name) { return Settings.System.getInt(App.app.getContentResolver(), name, 0) != 0; }
    private static boolean put(String name, boolean on) { return Settings.System.putInt(App.app.getContentResolver(), name, on ? 1 : 0); }

    @SuppressWarnings("deprecation") private static boolean wifiTo(boolean on) { return wifi().setWifiEnabled(on); }
    @SuppressWarnings({"deprecation", "MissingPermission"}) private static boolean blueTo(boolean on) { return blue() != null && (on ? blue().enable() : blue().disable()); }

    /** Android tells everyone when the hotspot goes on or off, and keeps the last word on it. */
    private static boolean hotspot() {
        Intent last = App.app.registerReceiver(null, new IntentFilter("android.net.wifi.WIFI_AP_STATE_CHANGED"));
        int state = last == null ? 11 : last.getIntExtra("wifi_state", 11);
        return state == 12 || state == 13; // going on, on
    }

    private static boolean dark() {
        int mode = the(UiModeManager.class).getNightMode();
        if (mode == UiModeManager.MODE_NIGHT_YES || mode == UiModeManager.MODE_NIGHT_NO) return mode == UiModeManager.MODE_NIGHT_YES;
        return (App.app.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
    }

    /** name: one of the above. on: how it should be, or nothing to only look. after: in so many seconds, because it cuts the line to home. */
    static JSONObject flip(JSONObject o) throws JSONException {
        if (o.optInt("after") > 0) {
            if (!Touch.allowed() && ALL.containsKey(o.optString("name")) && ALL.get(o.optString("name")).way == null) return Does.need("hands");
            JSONObject then = new JSONObject(o.toString());
            then.remove("after");
            new Thread(() -> {
                SystemClock.sleep(o.optInt("after") * 1000L);
                try { flip(then); } catch (JSONException | RuntimeException e) { Log.w("ARCON", "Could not switch it later: " + e.getMessage()); }
            }, "switch").start();
            return new JSONObject().put("later", true);
        }
        String name = o.optString("name");
        One one = ALL.get(name);
        if (one == null || name.equals("nfc") && nfc() == null || name.equals("bluetooth") && blue() == null) return new JSONObject().put("none", true);
        boolean was = one.now.on();
        JSONObject out = new JSONObject().put("was", was).put("now", was);
        if (!o.has("on") || was == o.getBoolean("on")) return out;
        boolean on = o.getBoolean("on");
        if (one.way != null) {
            if (!one.may.isEmpty() && !Does.may(one.may)) return Does.need(one.may);
            boolean took = false;
            try { took = one.way.to(on); } catch (SecurityException e) { Log.i("ARCON", name + ": the phone does not allow the direct way"); }
            if (took && becomes(one.now, on, 6000)) return out.put("now", on);
        }
        if (one.tiles.length == 0) return out.put("now", one.now.on());
        if (!Touch.allowed()) return Does.need("hands");
        String trouble = Touch.tile(one.tiles, one.now, on);
        out.put("now", one.now.on());
        return trouble.isEmpty() ? out : out.put("why", trouble);
    }

    static boolean becomes(Now now, boolean on, long ms) {
        for (long end = SystemClock.elapsedRealtime() + ms; SystemClock.elapsedRealtime() < end; SystemClock.sleep(80)) if (now.on() == on) return true;
        return now.on() == on;
    }

    /** All of them, for "what is switched on?". */
    static JSONObject all() throws JSONException {
        JSONObject out = new JSONObject();
        for (Map.Entry<String, One> e : ALL.entrySet()) {
            if (e.getKey().equals("nfc") && nfc() == null) continue;
            try { out.put(e.getKey(), e.getValue().now.on()); } catch (RuntimeException x) { /* this phone does not say */ }
        }
        return out;
    }
}
