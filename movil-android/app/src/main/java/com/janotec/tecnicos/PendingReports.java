package com.janotec.tecnicos;

import android.content.Context;
import android.util.Log;

import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;
import java.util.function.BooleanSupplier;

final class PendingReports {
    private final Context context;
    private final PendingActas.Sender sender;

    PendingReports(Context context, PendingActas.Sender sender) {
        this.context = context;
        this.sender = sender;
    }

    static String filename(String account, String radicado) {
        return "informe-" + PendingActas.filename(account, radicado);
    }

    JSONObject register(OfflineAgenda storage, JSONObject draft) throws Exception {
        JSONObject result = sender.send(draft.getString("radicado"), draft);
        JSONObject receipt = new JSONObject()
                .put("campos", result.getJSONObject("campos"))
                .put("version", result.getString("version"))
                .put("estado_servidor", result.optString("estado"))
                .put("editable_servidor", result.optBoolean("editable", true))
                .put("sincronizado", true);
        storage.save(receipt, Long.MAX_VALUE);
        return result;
    }

    void markForReview(OfflineAgenda storage, JSONObject draft, String message) throws Exception {
        draft.put("error_envio", message);
        storage.save(draft, Long.MAX_VALUE);
    }

    Map<String, JSONObject> synchronize(String account, String accountId, BooleanSupplier active) {
        Map<String, JSONObject> receipts = new HashMap<>();
        File[] files = context.getNoBackupFilesDir().listFiles((dir, name) -> name.matches("informe-acta-[a-f0-9-]{36}"));
        if (files == null || accountId.isEmpty()) return receipts;
        for (File file : files) {
            if (!active.getAsBoolean()) break;
            OfflineAgenda storage = new OfflineAgenda(context, file.getName());
            try {
                JSONObject draft = storage.load();
                if (draft == null || !draft.optBoolean("pendiente") || draft.has("error_envio")
                        || !accountId.equals(draft.optString("usuario_id"))) continue;
                String radicado = draft.optString("radicado");
                if (radicado.isEmpty() || !file.getName().equals(filename(account, radicado))) continue;
                try {
                    receipts.put(radicado, register(storage, draft));
                } catch (TicketsApi.ReportRequiresReview error) {
                    markForReview(storage, draft, error.getMessage());
                } catch (IOException error) {
                    break;
                }
            } catch (Exception error) {
                Log.w("JanotecInformes", "No se pudo procesar un informe pendiente: " + error.getClass().getSimpleName());
            }
        }
        return receipts;
    }
}
