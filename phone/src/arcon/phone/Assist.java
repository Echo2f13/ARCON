package arcon.phone;

import android.os.Bundle;
import android.service.voice.VoiceInteractionService;

/** Makes ARCON the phone's assistant: the power button opens it, and it may listen for its name after a restart too. */
public final class Assist extends VoiceInteractionService {
    private static Assist now;

    @Override public void onReady() { super.onReady(); now = this; Ears.update(); }
    @Override public void onShutdown() { now = null; super.onShutdown(); }
    @Override public void onLaunchVoiceAssistFromKeyguard() { startActivity(Hud.intent(this, "button")); }

    /** False if ARCON is not the phone's assistant. */
    static boolean call(String why) {
        if (now == null) return false;
        Bundle b = new Bundle();
        b.putString("why", why);
        now.showSession(b, 0);
        return true;
    }
}
