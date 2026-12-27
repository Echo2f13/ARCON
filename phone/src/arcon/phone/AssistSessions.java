package arcon.phone;

import android.os.Bundle;
import android.service.voice.VoiceInteractionSession;
import android.service.voice.VoiceInteractionSessionService;

/** The phone calls its assistant. ARCON has a window of its own for that. */
public final class AssistSessions extends VoiceInteractionSessionService {
    @Override public VoiceInteractionSession onNewSession(Bundle args) {
        return new VoiceInteractionSession(this) {
            @Override public void onPrepareShow(Bundle args, int flags) { setUiEnabled(false); }
            @Override public void onShow(Bundle args, int flags) {
                super.onShow(args, flags);
                String why = args == null ? null : args.getString("why");
                startAssistantActivity(Hud.intent(getContext(), why == null ? "button" : why));
                hide();
            }
        };
    }
}
