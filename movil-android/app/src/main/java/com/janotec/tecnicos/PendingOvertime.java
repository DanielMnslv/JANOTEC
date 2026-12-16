package com.janotec.tecnicos;

import android.content.Context;
import android.util.Log;

import org.json.JSONObject;

import java.util.function.BooleanSupplier;

final class PendingOvertime {
    interface Sender {
        JSONObject send(JSONObject draft) throws Exception;
    }

    private final Context context;
    private final Sender sender;

    PendingOvertime(Context context, Sender sender) {
        this.context = context;
        this.sender = sender;
    }

    OfflineAgenda storage(String account) {
        return new OfflineAgenda(context, "horas-" + PendingActas.filename(account, "horas"));
    }

    JSONObject localDraft(OfflineAgenda storage, String accountId) throws Exception {
        JSONObject draft = storage.load();
        if (draft == null || draft.has("comprobante")) return null;
        String owner = draft.optString("usuario_id");
        if (owner.isEmpty() && !draft.optBoolean("pendiente")) return draft;
        return !accountId.isEmpty() && accountId.equals(owner) ? draft : null;
    }

    JSONObject register(OfflineAgenda storage, JSONObject draft) throws Exception {
        JSONObject response = sender.send(draft);
        storage.save(new JSONObject().put("comprobante", response).put("envio", draft.getString("envio")));
        return response;
    }

    void markForReview(OfflineAgenda storage, JSONObject draft, String message) throws Exception {
        draft.put("error_envio", message);
        storage.save(draft, Long.MAX_VALUE);
    }

    JSONObject synchronize(String account, String accountId, BooleanSupplier active) {
        if (accountId.isEmpty() || !active.getAsBoolean()) return null;
        OfflineAgenda storage = storage(account);
        try {
            JSONObject draft = localDraft(storage, accountId);
            if (draft == null || !draft.optBoolean("pendiente") || draft.has("error_envio")) return null;
            try {
                return register(storage, draft);
            } catch (TicketsApi.OvertimeRequiresReview error) {
                markForReview(storage, draft, error.getMessage());
            }
        } catch (Exception error) {
            Log.w("JanotecHoras", "No se pudo procesar el reporte pendiente: " + error.getClass().getSimpleName());
        }
        return null;
    }
}
