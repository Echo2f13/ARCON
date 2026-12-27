package arcon.phone;

import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ResolveInfo;
import android.os.Bundle;
import android.os.RemoteException;
import android.speech.RecognitionListener;
import android.speech.RecognitionService;
import android.speech.SpeechRecognizer;

/** Android gives the assistant the job of writing down speech for other apps, too. ARCON passes it on to whoever did it before. */
public final class Hears extends RecognitionService {
    private SpeechRecognizer other;

    private interface Tell { void run() throws RemoteException; }
    private static void tell(Tell t) { try { t.run(); } catch (RemoteException e) { /* the app is gone */ } }

    @Override protected void onStartListening(Intent i, Callback c) {
        ComponentName who = null;
        for (ResolveInfo r : getPackageManager().queryIntentServices(new Intent(SERVICE_INTERFACE), 0)) {
            if (r.serviceInfo.packageName.equals(getPackageName())) continue;
            if (who == null || r.serviceInfo.packageName.startsWith("com.google.")) who = new ComponentName(r.serviceInfo.packageName, r.serviceInfo.name);
        }
        if (who == null) { tell(() -> c.error(SpeechRecognizer.ERROR_CLIENT)); return; }
        stop();
        other = SpeechRecognizer.createSpeechRecognizer(this, who);
        other.setRecognitionListener(new RecognitionListener() {
            @Override public void onReadyForSpeech(Bundle b) { tell(() -> c.readyForSpeech(b)); }
            @Override public void onBeginningOfSpeech() { tell(c::beginningOfSpeech); }
            @Override public void onRmsChanged(float v) { tell(() -> c.rmsChanged(v)); }
            @Override public void onBufferReceived(byte[] b) { tell(() -> c.bufferReceived(b)); }
            @Override public void onEndOfSpeech() { tell(c::endOfSpeech); }
            @Override public void onError(int e) { tell(() -> c.error(e)); stop(); }
            @Override public void onResults(Bundle b) { tell(() -> c.results(b)); stop(); }
            @Override public void onPartialResults(Bundle b) { tell(() -> c.partialResults(b)); }
            @Override public void onEvent(int kind, Bundle b) { }
        });
        other.startListening(i);
    }

    private void stop() { if (other != null) { other.destroy(); other = null; } }
    @Override protected void onStopListening(Callback c) { if (other != null) other.stopListening(); }
    @Override protected void onCancel(Callback c) { stop(); }
    @Override public void onDestroy() { stop(); super.onDestroy(); }
}
