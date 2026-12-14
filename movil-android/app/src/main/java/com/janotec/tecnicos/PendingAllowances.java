package com.janotec.tecnicos;

import android.content.Context;
import android.util.Log;

import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.BooleanSupplier;

final class PendingAllowances {
    interface Sender {
        JSONObject send(JSONObject draft) throws Exception;
    }

    private final Context context;
    private final Sender sender;

    PendingAllowances(Context context, Sender sender) {
        this.context = context;
        this.sender = sender;
    }

    static String filename(String account, String radicado) {
        return "viaticos-" + PendingActas.filename(account, radicado);
    }

    JSONObject register(OfflineAgenda storage, JSONObject draft) throws Exception {
        JSONObject receipt = sender.send(draft);
        storage.save(new JSONObject().put("comprobante", receipt).put("envio", draft.getString("envio")));
        return receipt;
    }

    void markForReview(OfflineAgenda storage, JSONObject draft, String message) throws Exception {
        draft.put("error_envio", message);
        storage.save(draft, Long.MAX_VALUE);
    }

    Map<String, JSONObject> synchronize(String account, String accountId, BooleanSupplier active) {
        Map<String, JSONObject> receipts = new LinkedHashMap<>();
        for (JSONObject draft : localDrafts(account, accountId).values()) {
            if (!active.getAsBoolean()) break;
            if (!draft.optBoolean("pendiente") || draft.has("error_envio")) continue;
            String radicado = draft.optString("radicado");
            OfflineAgenda storage = new OfflineAgenda(context, filename(account, radicado));
            try {
                receipts.put(radicado, register(storage, draft));
            } catch (TicketsApi.AllowanceRequiresReview error) {
                try {
                    markForReview(storage, draft, error.getMessage());
                } catch (Exception storageError) {
                    Log.w("JanotecViaticos", "No se pudo guardar la revisión", storageError);
                }
            } catch (IOException error) {
                break;
            } catch (Exception error) {
                Log.w("JanotecViaticos", "No se pudo procesar la solicitud: " + error.getClass().getSimpleName());
            }
        }
        return receipts;
    }

    Map<String, JSONObject> localDrafts(String account, String accountId) {
        Map<String, JSONObject> drafts = new LinkedHashMap<>();
        if (account.isEmpty()) return drafts;
        File[] files = context.getNoBackupFilesDir().listFiles((dir, name) -> name.matches("viaticos-acta-[a-f0-9-]{36}"));
        if (files == null) return drafts;
        for (File file : files) {
            OfflineAgenda storage = new OfflineAgenda(context, file.getName());
            try {
                JSONObject draft = storage.load();
                if (draft == null || draft.has("comprobante")) continue;
                String radicado = draft.optString("radicado");
                if (!file.getName().equals(filename(account, radicado))) continue;
                String owner = draft.optString("usuario_id");
                boolean legacyDraft = owner.isEmpty() && !draft.optBoolean("pendiente");
                if (legacyDraft || (!accountId.isEmpty() && accountId.equals(owner))) drafts.put(radicado, draft);
            } catch (Exception error) {
                Log.w("JanotecViaticos", "No se pudo abrir la solicitud: " + error.getClass().getSimpleName());
            }
        }
        return drafts;
    }
}
