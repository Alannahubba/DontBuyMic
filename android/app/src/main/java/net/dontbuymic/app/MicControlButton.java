package net.dontbuymic.app;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.text.TextUtils;
import android.view.Gravity;
import android.widget.Button;

/** Shared large Start/Stop control; native Button gives focus, click, and spoken label. */
final class MicControlButton extends Button {
    static final int BACKGROUND = 0xfff2f5fa;
    static final int INK = 0xff14243b;
    static final int MUTED = 0xff53657d;
    static final int ACCENT = 0xff245ee8;
    private boolean stopping;
    private boolean ready;

    MicControlButton(Context context) {
        super(context);
        setAllCaps(false);
        setGravity(Gravity.CENTER);
        setTextSize(14);
        setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        setLetterSpacing(0f);
        setMaxLines(2);
        setIncludeFontPadding(false);
        setPadding(dp(14), dp(26), dp(14), dp(19));
        setCompoundDrawablePadding(dp(6));
        setStateListAnimator(null);
        ready = true;
        setPresentation("시작", false);
    }

    private int dp(float value) {
        return Math.round(getResources().getDisplayMetrics().density * value);
    }

    void setPresentation(String actionLabel, boolean active) {
        if (TextUtils.equals(getText(), actionLabel) && stopping == active) return;
        stopping = active;
        setText(actionLabel);
        render();
    }

    @Override public void setEnabled(boolean enabled) {
        boolean changed = enabled != isEnabled();
        super.setEnabled(enabled);
        if (ready && changed) render();
    }

    private void render() {
        boolean enabled = isEnabled();
        int fill = enabled ? (stopping ? 0xffb91c39 : ACCENT) : 0xffdce3ee;
        int ink = enabled ? Color.WHITE : 0xff4d5e75;
        GradientDrawable circle = new GradientDrawable();
        circle.setShape(GradientDrawable.OVAL);
        circle.setColor(fill);
        setBackground(new RippleDrawable(ColorStateList.valueOf(0x44ffffff), circle, null));
        setTextColor(ink);
        Drawable symbol = new Symbol(stopping, ink);
        symbol.setBounds(0, 0, dp(42), dp(42));
        setCompoundDrawables(null, symbol, null, null);
        setPadding(dp(14), dp(25), dp(14), dp(19));
    }

    private static final class Symbol extends Drawable {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final boolean stop;

        Symbol(boolean stop, int color) {
            this.stop = stop;
            paint.setColor(color);
            paint.setStrokeWidth(2.15f);
            paint.setStrokeJoin(Paint.Join.ROUND);
            paint.setStrokeCap(Paint.Cap.ROUND);
        }

        @Override public void draw(Canvas canvas) {
            Rect b = getBounds();
            canvas.save();
            canvas.translate(b.left, b.top);
            canvas.scale(b.width() / 32f, b.height() / 32f);
            if (stop) {
                paint.setStyle(Paint.Style.FILL);
                canvas.drawRoundRect(7, 7, 25, 25, 3, 3, paint);
            } else {
                paint.setStyle(Paint.Style.STROKE);
                canvas.drawRoundRect(12, 3, 20, 20, 4, 4, paint);
                canvas.drawArc(8, 10, 24, 25, 0, 180, false, paint);
                canvas.drawLine(8, 14, 8, 17.5f, paint);
                canvas.drawLine(24, 14, 24, 17.5f, paint);
                canvas.drawLine(16, 25, 16, 29, paint);
                canvas.drawLine(12, 29, 20, 29, paint);
            }
            canvas.restore();
        }
        @Override public void setAlpha(int alpha) { paint.setAlpha(alpha); invalidateSelf(); }
        @Override public void setColorFilter(ColorFilter filter) { paint.setColorFilter(filter); invalidateSelf(); }
        @Override public int getOpacity() { return PixelFormat.TRANSLUCENT; }
    }
}
