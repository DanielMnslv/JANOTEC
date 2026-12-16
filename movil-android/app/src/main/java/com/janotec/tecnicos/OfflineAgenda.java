package com.janotec.tecnicos;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.concurrent.TimeUnit;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

final class OfflineAgenda {
    private static final String ALIAS = "janotec-tecnicos-agenda";
    private static final String TRANSFORMATION = "AES/GCM/NoPadding";
    private static final int IV_BYTES = 12;
    private final AtomicFile storage;

    OfflineAgenda(Context context) {
        this(context, "agenda-campo");
    }

    OfflineAgenda(Context context, String filename) {
        storage = new AtomicFile(new File(context.getNoBackupFilesDir(), filename));
    }

    private SecretKey key(boolean create) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey existing = (SecretKey) store.getKey(ALIAS, null);
        if (existing != null || !create) return existing;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build());
        return generator.generateKey();
    }

    void save(JSONObject agenda) throws Exception {
        save(agenda, System.currentTimeMillis() + TimeUnit.DAYS.toMillis(3));
    }

    void save(JSONObject agenda, long expires) throws Exception {
        byte[] plain = new JSONObject().put("vence", expires).put("agenda", agenda)
                .toString().getBytes(StandardCharsets.UTF_8);
        Cipher cipher = Cipher.getInstance(TRANSFORMATION);
        cipher.init(Cipher.ENCRYPT_MODE, key(true));
        byte[] iv = cipher.getIV();
        if (iv.length != IV_BYTES) throw new IllegalStateException("IV inesperado");
        byte[] encrypted = cipher.doFinal(plain);
        FileOutputStream stream = storage.startWrite();
        try {
            stream.write(iv);
            stream.write(encrypted);
            storage.finishWrite(stream);
        } catch (Exception error) {
            storage.failWrite(stream);
            throw error;
        }
    }

    JSONObject load() throws Exception {
        if (!storage.getBaseFile().exists()) return null;
        SecretKey key = key(false);
        if (key == null) {
            clear();
            return null;
        }
        byte[] bytes = storage.readFully();
        Cipher cipher = Cipher.getInstance(TRANSFORMATION);
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, Arrays.copyOf(bytes, IV_BYTES)));
        JSONObject record = new JSONObject(new String(cipher.doFinal(bytes, IV_BYTES, bytes.length - IV_BYTES),
                StandardCharsets.UTF_8));
        if (record.getLong("vence") > System.currentTimeMillis()) return record.getJSONObject("agenda");
        clear();
        return null;
    }

    void clear() {
        storage.delete();
    }
}
