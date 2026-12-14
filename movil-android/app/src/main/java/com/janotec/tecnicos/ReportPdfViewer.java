package com.janotec.tecnicos;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.pdf.PdfRenderer;
import android.os.ParcelFileDescriptor;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.concurrent.Executors;
import java.util.concurrent.ExecutorService;

final class ReportPdfViewer extends LinearLayout {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final TextView status;
    private final Button previous;
    private final Button next;
    private final ImageView image;
    private PdfRenderer renderer;
    private int current;
    private int count;

    ReportPdfViewer(Context context, byte[] document) {
        super(context);
        setOrientation(VERTICAL);
        status = new TextView(context);
        status.setText("Abriendo PDF…");
        addView(status);
        LinearLayout controls = new LinearLayout(context);
        previous = button(context, "Anterior", () -> render(current - 1));
        next = button(context, "Siguiente", () -> render(current + 1));
        controls.addView(previous, new LayoutParams(0, LayoutParams.WRAP_CONTENT, 1));
        controls.addView(next, new LayoutParams(0, LayoutParams.WRAP_CONTENT, 1));
        addView(controls);
        image = new ImageView(context);
        image.setAdjustViewBounds(true);
        image.setContentDescription("Página del informe aprobado");
        addView(image, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT));
        worker.execute(() -> initialize(document));
    }

    private static Button button(Context context, String text, Runnable action) {
        Button button = new Button(context);
        button.setText(text);
        button.setAllCaps(false);
        button.setEnabled(false);
        button.setOnClickListener(view -> action.run());
        return button;
    }

    private void initialize(byte[] document) {
        File scratch = null;
        try {
            scratch = File.createTempFile("informe-", ".pdf", getContext().getCacheDir());
            try (FileOutputStream file = new FileOutputStream(scratch)) {
                file.write(document);
            }
            ParcelFileDescriptor descriptor = ParcelFileDescriptor.open(scratch, ParcelFileDescriptor.MODE_READ_ONLY);
            if (scratch.delete()) scratch = null;
            try {
                renderer = new PdfRenderer(descriptor);
            } catch (Exception error) {
                descriptor.close();
                throw error;
            }
            count = renderer.getPageCount();
            if (count < 1) throw new IOException("PDF vacío");
            renderPage(0);
        } catch (Exception error) {
            post(() -> status.setText("No se pudo abrir el PDF."));
        } finally {
            if (scratch != null) scratch.delete();
        }
    }

    private void render(int index) {
        previous.setEnabled(false);
        next.setEnabled(false);
        worker.execute(() -> renderPage(index));
    }

    private void renderPage(int index) {
        try (PdfRenderer.Page page = renderer.openPage(index)) {
            float scale = Math.min(1600f / page.getWidth(), 2000f / page.getHeight());
            Bitmap bitmap = Bitmap.createBitmap(Math.max(1, Math.round(page.getWidth() * scale)),
                    Math.max(1, Math.round(page.getHeight() * scale)), Bitmap.Config.ARGB_8888);
            bitmap.eraseColor(Color.WHITE);
            page.render(bitmap, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
            post(() -> {
                current = index;
                image.setImageBitmap(bitmap);
                status.setText("Página " + (index + 1) + " de " + count);
                previous.setEnabled(index > 0);
                next.setEnabled(index + 1 < count);
            });
        } catch (RuntimeException error) {
            post(() -> {
                status.setText("No se pudo dibujar esta página.");
                previous.setEnabled(current > 0);
                next.setEnabled(current + 1 < count);
            });
        }
    }

    @Override protected void onDetachedFromWindow() {
        if (!worker.isShutdown()) {
            worker.execute(() -> {
                if (renderer != null) renderer.close();
            });
            worker.shutdown();
        }
        super.onDetachedFromWindow();
    }
}
