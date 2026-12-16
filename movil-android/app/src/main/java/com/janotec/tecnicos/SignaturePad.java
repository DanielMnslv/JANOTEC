package com.janotec.tecnicos;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Rect;
import android.util.Base64;
import android.view.MotionEvent;
import android.view.View;

import java.io.ByteArrayOutputStream;

final class SignaturePad extends View {
    private final Bitmap signature = Bitmap.createBitmap(720, 280, Bitmap.Config.ARGB_8888);
    private final Canvas ink = new Canvas(signature);
    private final Paint pen = new Paint(Paint.ANTI_ALIAS_FLAG);
    private boolean signed;
    private float lastX;
    private float lastY;

    SignaturePad(Context context, String saved) {
        super(context);
        setBackgroundColor(Color.WHITE);
        setContentDescription("Área para dibujar la firma");
        pen.setColor(Color.BLACK);
        pen.setStrokeWidth(4);
        pen.setStrokeCap(Paint.Cap.ROUND);
        if (!saved.isEmpty()) {
            byte[] bytes = Base64.decode(saved, Base64.DEFAULT);
            Bitmap old = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
            if (old != null) {
                ink.drawBitmap(old, null, new Rect(0, 0, signature.getWidth(), signature.getHeight()), null);
                old.recycle();
                signed = true;
            }
        }
    }

    @Override protected void onDraw(Canvas canvas) {
        canvas.drawBitmap(signature, null, new Rect(0, 0, getWidth(), getHeight()), pen);
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        float x = event.getX() * signature.getWidth() / getWidth();
        float y = event.getY() * signature.getHeight() / getHeight();
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                getParent().requestDisallowInterceptTouchEvent(true);
                lastX = x;
                lastY = y;
                return true;
            case MotionEvent.ACTION_MOVE:
                if (lastX != x || lastY != y) {
                    ink.drawLine(lastX, lastY, x, y, pen);
                    lastX = x;
                    lastY = y;
                    signed = true;
                    invalidate();
                }
                return true;
            case MotionEvent.ACTION_UP:
                getParent().requestDisallowInterceptTouchEvent(false);
                performClick();
                return true;
            case MotionEvent.ACTION_CANCEL:
                getParent().requestDisallowInterceptTouchEvent(false);
                return true;
            default:
                return true;
        }
    }

    @Override public boolean performClick() {
        super.performClick();
        return true;
    }

    void clear() {
        signature.eraseColor(Color.TRANSPARENT);
        signed = false;
        invalidate();
    }

    String encode() {
        if (!signed) return "";
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        signature.compress(Bitmap.CompressFormat.PNG, 100, out);
        return Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
    }
}
