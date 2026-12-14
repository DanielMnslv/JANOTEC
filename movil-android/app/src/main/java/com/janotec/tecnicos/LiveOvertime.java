package com.janotec.tecnicos;

import android.content.Context;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.function.BooleanSupplier;

/**
 * Cola cifrada de los momentos de horas extras tomados en el celular (inicio y fin con foto y ubicación).
 * Se envían en orden; si no hay señal se quedan guardados con la hora en que se tomaron y se envían al volver
 * la conexión. Un momento que JANOTEC rechaza queda marcado para revisión y detiene la cola hasta resolverlo.
 */
final class LiveOvertime {
    interface Sender {
        JSONObject send(JSONObject moment) throws Exception;
    }

    private final Context context;
    private final Sender sender;

    LiveOvertime(Context context, Sender sender) {
        this.context = context;
        this.sender = sender;
    }

    private OfflineAgenda storage(String account) {
        return new OfflineAgenda(context, "horas-vivo-" + PendingActas.filename(account, "horas-vivo"));
    }

    /** Momentos pendientes de este usuario, en el orden en que se tomaron. */
    synchronized List<JSONObject> pending(String account, String accountId) {
        List<JSONObject> moments = new ArrayList<>();
        try {
            JSONObject queue = storage(account).load();
            JSONArray items = queue == null ? null : queue.optJSONArray("momentos");
            if (items != null) for (int i = 0; i < items.length(); i++) {
                JSONObject moment = items.optJSONObject(i);
                if (moment != null && accountId.equals(moment.optString("usuario_id"))) moments.add(moment);
            }
        } catch (Exception error) {
            Log.w("JanotecHorasVivo", "No se pudo leer la cola: " + error.getClass().getSimpleName());
        }
        return moments;
    }

    synchronized void add(String account, JSONObject moment) throws Exception {
        OfflineAgenda storage = storage(account);
        JSONObject queue = storage.load();
        if (queue == null) queue = new JSONObject().put("momentos", new JSONArray());
        queue.getJSONArray("momentos").put(moment);
        storage.save(queue, Long.MAX_VALUE);
    }

    synchronized void remove(String account, String momentId) throws Exception {
        OfflineAgenda storage = storage(account);
        JSONObject queue = storage.load();
        if (queue == null) return;
        JSONArray items = queue.getJSONArray("momentos");
        JSONArray kept = new JSONArray();
        for (int i = 0; i < items.length(); i++) {
            JSONObject moment = items.optJSONObject(i);
            if (moment != null && !momentId.equals(moment.optString("id"))) kept.put(moment);
        }
        storage.save(queue.put("momentos", kept), Long.MAX_VALUE);
    }

    private synchronized void markForReview(String account, String momentId, String message) throws Exception {
        OfflineAgenda storage = storage(account);
        JSONObject queue = storage.load();
        if (queue == null) return;
        JSONArray items = queue.getJSONArray("momentos");
        for (int i = 0; i < items.length(); i++) {
            JSONObject moment = items.optJSONObject(i);
            if (moment == null || !momentId.equals(moment.optString("id"))) continue;
            if (message == null) moment.remove("error_envio");
            else moment.put("error_envio", message);
        }
        storage.save(queue, Long.MAX_VALUE);
    }

    /** Quita el aviso de revisión para volver a intentar el envío. */
    void retry(String account, String momentId) throws Exception {
        markForReview(account, momentId, null);
    }

    /** Envía lo pendiente en orden y devuelve los comprobantes de JANOTEC (vacío si no hubo envíos). */
    List<JSONObject> synchronize(String account, String accountId, BooleanSupplier active) {
        List<JSONObject> receipts = new ArrayList<>();
        if (accountId.isEmpty()) return receipts;
        for (JSONObject moment : pending(account, accountId)) {
            if (!active.getAsBoolean() || moment.has("error_envio")) break;
            try {
                JSONObject receipt = sender.send(moment);
                remove(account, moment.optString("id"));
                receipts.add(receipt);
            } catch (TicketsApi.OvertimeRequiresReview error) {
                try {
                    markForReview(account, moment.optString("id"), error.getMessage());
                } catch (Exception storageError) {
                    Log.w("JanotecHorasVivo", "No se pudo marcar para revisión.");
                }
                break;
            } catch (IOException error) {
                break; // Sin señal: se reintenta con la próxima conexión, con el mismo identificador.
            } catch (Exception error) {
                Log.w("JanotecHorasVivo", "No se pudo enviar un momento: " + error.getClass().getSimpleName());
                break;
            }
        }
        return receipts;
    }
}
