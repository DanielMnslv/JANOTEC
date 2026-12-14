package com.janotec.tecnicos;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Entrega a la app de cámara un archivo temporal donde guardar la foto a resolución completa.
 * Solo existe una captura a la vez (cache/captura.jpg) y nadie más puede abrirla: el permiso se concede
 * a la cámara únicamente durante la toma.
 */
public final class PhotoProvider extends ContentProvider {
    static final String AUTHORITY = "com.janotec.tecnicos.fotos";
    static final Uri CAPTURE = Uri.parse("content://" + AUTHORITY + "/captura.jpg");

    static File captureFile(android.content.Context context) {
        return new File(context.getCacheDir(), "captura.jpg");
    }

    @Override public boolean onCreate() {
        return true;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!CAPTURE.equals(uri)) throw new FileNotFoundException("Archivo no disponible.");
        return ParcelFileDescriptor.open(captureFile(getContext()), ParcelFileDescriptor.parseMode(mode));
    }

    @Override public String getType(Uri uri) {
        return "image/jpeg";
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] args, String order) {
        MatrixCursor cursor = new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        cursor.addRow(new Object[]{"captura.jpg", captureFile(getContext()).length()});
        return cursor;
    }

    @Override public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override public int delete(Uri uri, String selection, String[] args) {
        return 0;
    }

    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) {
        return 0;
    }
}
