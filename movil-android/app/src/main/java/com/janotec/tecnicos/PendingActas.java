package com.janotec.tecnicos;

import android.content.Context;
import android.util.Log;

import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.function.BooleanSupplier;

final class PendingActas {
    interface Sender {
        JSONObject send(String radicado, JSONObject draft) throws Exception;
    }

    private final Context context;
    private final Sender sender;

    PendingActas(Context context, Sender sender) {
        this.context = context;
        this.sender = sender;
    }

    static String filename(String account, String radicado) {
        return "acta-" + UUID.nameUUIDFromBytes((account + "\n" + radicado).getBytes(StandardCharsets.UTF_8));
    }

    int register(OfflineAgenda storage, JSONObject draft) throws Exception {
        int number = sender.send(draft.getString("radicado"), draft).getInt("numero");
        storage.save(new JSONObject().put("numero_acta", number), Long.MAX_VALUE);
        return number;
    }

    void markForReview(OfflineAgenda storage, JSONObject draft, String error) throws Exception {
        draft.put("error_envio", error);
        storage.save(draft, Long.MAX_VALUE);
    }

    java.util.List<JSONObject> unplannedDrafts(String account, String accountId) {
        java.util.List<JSONObject> drafts = new java.util.ArrayList<>();
        if (account.isEmpty() || accountId.isEmpty()) return drafts;
        File[] files = draftFiles();
        if (files == null) return drafts;
        for (File file : files) {
            try {
                JSONObject draft = new OfflineAgenda(context, file.getName()).load();
                if (draft == null || !accountId.equals(draft.optString("usuario_id"))) continue;
                String reference = draft.optString("radicado");
                if (reference.startsWith("SIN-PROGRAMAR-") && draft.has("empresa") && draft.has("sede")
                        && file.getName().equals(filename(account, reference))) drafts.add(draft);
            } catch (Exception error) {
                Log.w("JanotecActas", "No se pudo leer un borrador guardado");
            }
        }
        return drafts;
    }

    private File[] draftFiles() {
        return context.getNoBackupFilesDir().listFiles((dir, name) -> name.matches("acta-[a-f0-9-]{36}"));
    }

    Map<String, Integer> synchronize(String account, String accountId, Map<String, String> legacyRadicados,
                                     BooleanSupplier active) {
        File[] files = draftFiles();
        Map<String, Integer> receipts = new HashMap<>();
        if (files == null || accountId.isEmpty()) return receipts;

        for (File file : files) {
            if (!active.getAsBoolean()) break;
            OfflineAgenda storage = new OfflineAgenda(context, file.getName());
            try {
                JSONObject draft = storage.load();
                if (draft == null || !draft.optBoolean("pendiente") || draft.has("error_envio")
                        || !accountId.equals(draft.optString("usuario_id"))) continue;
                String radicado = draft.optString("radicado", legacyRadicados.get(file.getName()));
                if (radicado == null || radicado.isEmpty() || !file.getName().equals(filename(account, radicado))) continue;
                draft.put("radicado", radicado);
                try {
                    receipts.put(radicado, register(storage, draft));
                } catch (TicketsApi.ActaRequiresReview error) {
                    markForReview(storage, draft, error.getMessage());
                } catch (IOException error) {
                    break; // Keep the same queued payload and ID for the next connection.
                }
            } catch (Exception error) {
                Log.w("JanotecActas", "No se pudo procesar un acta pendiente: " + error.getClass().getSimpleName());
            }
        }
        return receipts;
    }
}
