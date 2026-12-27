package arcon.phone;

import android.app.Activity;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.os.Bundle;
import android.view.MotionEvent;
import android.view.View;

/** For the tests: a page with stripes and text, to see what goes soft, and which touches get through. */
public final class Backdrop extends Activity {
    static int touches;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        setContentView(new View(this) {
            @Override protected void onDraw(Canvas c) {
                Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
                int[] colors = {0xfff2e6d0, 0xffc77b6d, 0xff24345c, 0xffffffff, 0xff2f6b4f, 0xffe8b84a};
                for (int y = 0, i = 0; y < getHeight(); y += 150, i++) {
                    p.setColor(colors[i % colors.length]);
                    c.drawRect(0, y, getWidth(), y + 150, p);
                    p.setColor(i % 3 == 2 ? Color.WHITE : Color.BLACK);
                    p.setTextSize(52);
                    c.drawText("Sample page, line " + (i + 1) + " of the test", 40, y + 95, p);
                }
            }
            @Override public boolean onTouchEvent(MotionEvent e) { if (e.getAction() == MotionEvent.ACTION_DOWN) touches++; return true; }
        });
    }
}
