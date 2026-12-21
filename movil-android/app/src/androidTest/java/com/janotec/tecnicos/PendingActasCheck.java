package com.janotec.tecnicos;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.pdf.PdfDocument;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;
import org.json.JSONArray;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

public final class PendingActasCheck extends Instrumentation {
    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        start();
    }

    @Override public void onStart() {
        String account = "prueba-" + UUID.randomUUID();
        String accountId = UUID.randomUUID().toString();
        String radicado = "JNT-PRUEBA";
        String upload = UUID.randomUUID().toString();
        OfflineAgenda storage = new OfflineAgenda(getTargetContext(), PendingActas.filename(account, radicado));
        Bundle result = new Bundle();
        int status = Activity.RESULT_CANCELED;
        try {
            JSONObject draft = new JSONObject().put("radicado", radicado).put("envio", upload)
                    .put("usuario_id", accountId).put("pendiente", true)
                    .put("foto", "foto").put("firma_tecnico", "firma")
                    .put("consumo_inventario", new JSONObject()
                            .put("activos", new JSONArray().put("17"))
                            .put("insumos", new JSONObject().put("31", "2.5")))
                    .put("relacion_equipos", new JSONObject()
                            .put("equipos", new JSONArray().put(new JSONObject().put("equipo", "Domo").put("propiedad", "cliente")))
                            .put("utilizados", new JSONArray().put(new JSONObject().put("equipo", "Cable").put("cantidad", "2")))
                            .put("retirados", new JSONArray().put(new JSONObject().put("equipo", "Sensor").put("propiedad", "cliente")))
                            .put("requeridos", new JSONArray().put(new JSONObject().put("equipo", "Fuente"))));
            storage.save(draft, Long.MAX_VALUE);
            AtomicInteger attempts = new AtomicInteger();
            PendingActas queue = new PendingActas(getTargetContext(), (ticket, payload) -> {
                verify(radicado.equals(ticket), "Cambió el radicado");
                verify(upload.equals(payload.getString("envio")), "Cambió el identificador del envío");
                verify("foto".equals(payload.getString("foto")) && "firma".equals(payload.getString("firma_tecnico")),
                        "Se perdió evidencia del acta");
                ByteArrayOutputStream multipart = new ByteArrayOutputStream();
                TicketsApi.writeEquipment(multipart, "prueba", payload.getJSONObject("relacion_equipos"));
                TicketsApi.writeInventory(multipart, "prueba", payload.getJSONObject("consumo_inventario"));
                String body = new String(multipart.toByteArray(), StandardCharsets.UTF_8);
                for (String group : ActaEquipment.GROUPS) {
                    verify(body.contains(group + "-TOTAL_FORMS\"\r\n\r\n1"), "No se serializó " + group);
                }
                verify(body.contains("utilizados-0-cantidad\"\r\n\r\n2"), "Se perdió la cantidad del material");
                verify(body.contains("usar_activo\"\r\n\r\n17")
                        && body.contains("usar_insumo_31\"\r\n\r\n2.5"), "Se perdió el consumo de inventario");
                if (attempts.incrementAndGet() == 1) throw new IOException("Red interrumpida");
                return new JSONObject().put("numero", 10001);
            });
            queue.synchronize("otra cuenta", "otro usuario", Collections.emptyMap(), () -> true);
            verify(attempts.get() == 0, "Otra cuenta pudo enviar el acta");
            verify(queue.synchronize(account, accountId, Collections.emptyMap(), () -> true).isEmpty(),
                    "El fallo de red se reportó como éxito");
            verify(storage.load().getBoolean("pendiente"), "Se perdió el pendiente");
            verify(queue.synchronize(account, accountId, Collections.emptyMap(), () -> true).get(radicado) == 10001,
                    "El reintento no devolvió el número");
            verify(storage.load().getInt("numero_acta") == 10001, "No quedó guardado el comprobante");
            queue.synchronize(account, accountId, Collections.emptyMap(), () -> true);
            verify(attempts.get() == 2, "El acta registrada se volvió a enviar");
            checkUnplannedActQueue(account, accountId);
            checkReportQueue(account, accountId, radicado);
            checkOvertimeQueue(account, accountId);
            checkAllowanceQueue(account, accountId, radicado);
            checkOfflineActCatalog(account, accountId);
            checkPdfViewer();
            result.putString("stream", "OK: actas, actas sin visita, informes, horas extras, viáticos y visor PDF.");
            status = Activity.RESULT_OK;
        } catch (Exception error) {
            result.putString("stream", "Falló la prueba: " + error);
        } finally {
            storage.clear();
            finish(status, result);
        }
    }

    private void checkOfflineActCatalog(String account, String accountId) throws Exception {
        OfflineAgenda catalog = new OfflineAgenda(getTargetContext(), "catalogo-" + PendingActas.filename(account, accountId));
        String reference = "SIN-PROGRAMAR-18-22";
        OfflineAgenda draftStorage = new OfflineAgenda(getTargetContext(), PendingActas.filename(account, reference));
        catalog.save(new JSONObject().put("clientes", new JSONArray().put(new JSONObject()
                .put("id", 17).put("nombre", "Cliente de prueba").put("ciudad", "Neiva")
                .put("sedes", new JSONArray().put(new JSONObject().put("id", 21).put("nombre", "Sede de prueba"))))
                .put(new JSONObject().put("id", 18).put("nombre", "Segundo cliente").put("ciudad", "Ibagué")
                        .put("sedes", new JSONArray().put(new JSONObject().put("id", 22).put("nombre", "Bodega Técnica"))))));
        Activity activity = startActivitySync(new Intent(getTargetContext(), MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        try {
            AtomicReference<Exception> failure = new AtomicReference<>();
            runOnMainSync(() -> {
                try {
                    java.lang.reflect.Field agenda = MainActivity.class.getDeclaredField("agenda");
                    agenda.setAccessible(true);
                    agenda.set(activity, new JSONObject().put("cuenta_local", account).put("usuario_id", accountId));
                    java.lang.reflect.Field offline = MainActivity.class.getDeclaredField("viewingOffline");
                    offline.setAccessible(true);
                    offline.setBoolean(activity, true);
                    java.lang.reflect.Method open = MainActivity.class.getDeclaredMethod("unplannedAct");
                    open.setAccessible(true);
                    open.invoke(activity);
                } catch (Exception error) {
                    failure.set(error);
                }
            });
            if (failure.get() != null) throw failure.get();
            boolean found = false;
            for (int attempt = 0; attempt < 25 && !found; attempt++) {
                android.os.SystemClock.sleep(100);
                AtomicReference<Boolean> visible = new AtomicReference<>(false);
                runOnMainSync(() -> {
                    android.view.View root = activity.getWindow().getDecorView();
                    visible.set(hasText(root, "Elegir sede") && hasText(root, "Cliente de prueba"));
                });
                found = visible.get();
            }
            verify(found, "El selector no abrió el catálogo guardado en modo sin conexión");
            AtomicReference<Exception> searchFailure = new AtomicReference<>();
            runOnMainSync(() -> {
                try {
                    android.view.View root = activity.getWindow().getDecorView();
                    android.widget.EditText search = findEditText(root, "Buscar cliente o sede");
                    verify(search != null, "No se mostró la búsqueda de clientes");
                    java.util.ArrayList<android.view.View> candidates = new java.util.ArrayList<>();
                    root.findViewsWithText(candidates, "Cliente", android.view.View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION);
                    android.widget.Spinner selector = (android.widget.Spinner) candidates.stream()
                            .filter(view -> view instanceof android.widget.Spinner).findFirst().orElse(null);
                    verify(selector != null, "No se mostró el selector de clientes");
                    search.setText("bodega tecnica");
                    verify(selector.getCount() == 1 && "Segundo cliente".equals(selector.getItemAtPosition(0)),
                            "La búsqueda por sede seleccionó un cliente incorrecto");
                    search.setText("no existe en el catálogo");
                    verify(selector.getCount() == 0 && hasText(root, "No hay clientes o sedes que coincidan."),
                            "No se mostró el estado sin coincidencias");
                    search.setText("");
                    verify(selector.getCount() == 2, "La lista no se restauró al limpiar la búsqueda");
                } catch (Exception error) {
                    searchFailure.set(error);
                }
            });
            if (searchFailure.get() != null) throw searchFailure.get();

            JSONObject visit = new JSONObject().put("radicado", reference).put("empresa", "18").put("sede_id", "22")
                    .put("version_acta", "sin-programar").put("cliente", "Segundo cliente").put("nombre_sede", "Bodega Técnica");
            openTestScreen(activity, "actaDraft", visit);
            String diagnosis = "Diagnóstico guardado sin conexión";
            onScreenText(activity, "Guardar borrador en este celular", button -> {
                android.widget.EditText field = findEditText(activity.getWindow().getDecorView(), "Diagnóstico");
                if (field == null) return;
                field.setText(diagnosis);
                button.performClick();
            });
            onScreenText(activity, "Borrador guardado en este celular.", view -> { });
            JSONObject saved = draftStorage.load();
            verify(saved != null && diagnosis.equals(saved.optString("diagnostico"))
                            && "18".equals(saved.optString("empresa")) && "22".equals(saved.optString("sede"))
                            && !saved.optBoolean("pendiente"),
                    "El borrador no conservó el diagnóstico, el cliente o la sede");
            openTestScreen(activity, "unplannedActDrafts", null);
            onScreenText(activity, "Segundo cliente · Bodega Técnica\nBorrador", android.view.View::performClick);
            onScreenText(activity, diagnosis, view -> { });
        } finally {
            runOnMainSync(activity::finish);
            catalog.clear();
            draftStorage.clear();
        }
    }

    private void openTestScreen(Activity activity, String screen, JSONObject item) throws Exception {
        AtomicReference<Exception> failure = new AtomicReference<>();
        runOnMainSync(() -> {
            try {
                java.lang.reflect.Method method = item == null
                        ? MainActivity.class.getDeclaredMethod(screen)
                        : MainActivity.class.getDeclaredMethod(screen, JSONObject.class);
                method.setAccessible(true);
                if (item == null) method.invoke(activity);
                else method.invoke(activity, item);
            } catch (Exception error) {
                failure.set(error);
            }
        });
        if (failure.get() != null) throw failure.get();
    }

    private void onScreenText(Activity activity, String text, java.util.function.Consumer<android.view.View> action)
            throws Exception {
        AtomicReference<Boolean> found = new AtomicReference<>(false);
        for (int attempt = 0; attempt < 40 && !found.get(); attempt++) {
            runOnMainSync(() -> {
                android.view.View view = findText(activity.getWindow().getDecorView(), text);
                if (view == null) return;
                action.accept(view);
                found.set(true);
            });
            if (!found.get()) android.os.SystemClock.sleep(100);
        }
        verify(found.get(), "No apareció en pantalla: " + text);
    }

    private android.widget.EditText findEditText(android.view.View view, String hint) {
        if (view instanceof android.widget.EditText) {
            android.widget.EditText field = (android.widget.EditText) view;
            if (hint.equals(String.valueOf(field.getHint()))) return field;
        }
        if (view instanceof android.view.ViewGroup) {
            android.view.ViewGroup group = (android.view.ViewGroup) view;
            for (int index = 0; index < group.getChildCount(); index++) {
                android.widget.EditText field = findEditText(group.getChildAt(index), hint);
                if (field != null) return field;
            }
        }
        return null;
    }

    private boolean hasText(android.view.View view, String text) {
        return findText(view, text) != null;
    }

    private android.view.View findText(android.view.View view, String text) {
        if (view instanceof TextView && text.contentEquals(((TextView) view).getText())) return view;
        if (view instanceof android.view.ViewGroup) {
            android.view.ViewGroup group = (android.view.ViewGroup) view;
            for (int index = 0; index < group.getChildCount(); index++) {
                android.view.View match = findText(group.getChildAt(index), text);
                if (match != null) return match;
            }
        }
        return null;
    }

    private void checkUnplannedActQueue(String account, String accountId) throws Exception {
        String reference = "SIN-PROGRAMAR-17-21";
        String upload = UUID.randomUUID().toString();
        OfflineAgenda storage = new OfflineAgenda(getTargetContext(), PendingActas.filename(account, reference));
        AtomicInteger attempts = new AtomicInteger();
        PendingActas queue = new PendingActas(getTargetContext(), (key, draft) -> {
            verify(reference.equals(key) && upload.equals(draft.getString("envio"))
                            && "17".equals(draft.getString("empresa")) && "21".equals(draft.getString("sede")),
                    "El reintento cambió el identificador, cliente o sede del acta sin visita");
            if (attempts.incrementAndGet() == 1) throw new IOException("Red interrumpida");
            return new JSONObject().put("numero", 10003);
        });
        try {
            storage.save(new JSONObject().put("radicado", reference).put("envio", upload)
                    .put("usuario_id", accountId).put("pendiente", true).put("empresa", "17").put("sede", "21"),
                    Long.MAX_VALUE);
            verify(queue.unplannedDrafts(account, accountId).size() == 1
                            && queue.unplannedDrafts(account, "otro usuario").isEmpty(),
                    "La lista de borradores no respetó la cuenta propietaria");
            queue.synchronize(account, "otro usuario", Collections.emptyMap(), () -> true);
            verify(attempts.get() == 0, "Otra cuenta pudo enviar el acta sin visita");
            verify(queue.synchronize(account, accountId, Collections.emptyMap(), () -> true).isEmpty(),
                    "El corte de red se registró como éxito");
            Integer receipt = queue.synchronize(account, accountId, Collections.emptyMap(), () -> true).get(reference);
            verify(Integer.valueOf(10003).equals(receipt) && storage.load().getInt("numero_acta") == 10003,
                    "No se conservó el comprobante del acta sin visita");
            verify(queue.unplannedDrafts(account, accountId).isEmpty(), "El acta registrada sigue como borrador");
            queue.synchronize(account, accountId, Collections.emptyMap(), () -> true);
            verify(attempts.get() == 2, "Se reenvió el acta sin visita ya registrada");
        } finally {
            storage.clear();
        }
    }

    private void checkAllowanceQueue(String account, String accountId, String radicado) throws Exception {
        String id = UUID.randomUUID().toString();
        OfflineAgenda storage = new OfflineAgenda(getTargetContext(), PendingAllowances.filename(account, radicado));
        JSONObject draft = new JSONObject().put("envio", id).put("radicado", radicado)
                .put("usuario_id", accountId).put("pendiente", false).put("transporte", true);
        AtomicInteger attempts = new AtomicInteger();
        PendingAllowances queue = new PendingAllowances(getTargetContext(), local -> {
            JSONObject request = TicketsApi.allowancePayload(local);
            verify(id.equals(request.getString("envio")) && request.getBoolean("transporte"),
                    "Cambió la solicitud de viáticos al reintentar");
            verify(!request.has("pendiente") && !request.has("usuario_id") && !request.has("error_envio"),
                    "La solicitud incluyó metadatos locales");
            if (attempts.incrementAndGet() == 1) throw new IOException("Red interrumpida");
            return new JSONObject().put("numero", 10002);
        });
        try {
            storage.save(draft, Long.MAX_VALUE);
            verify(queue.localDrafts(account, accountId).containsKey(radicado)
                    && queue.localDrafts(account, "otro usuario").isEmpty()
                    && queue.localDrafts("otra cuenta", accountId).isEmpty(),
                    "El listado ocultó un borrador propio o mostró uno de otra cuenta");
            queue.synchronize(account, accountId, () -> true);
            storage.save(draft.put("pendiente", true), Long.MAX_VALUE);
            queue.synchronize(account, "otro usuario", () -> true);
            verify(attempts.get() == 0, "Se envió un borrador o una solicitud de otra cuenta");
            verify(queue.synchronize(account, accountId, () -> true).isEmpty()
                    && storage.load().getBoolean("pendiente"), "Se perdió la solicitud al caer la red");
            JSONObject receipt = queue.synchronize(account, accountId, () -> true).get(radicado);
            verify(receipt != null && storage.load().getJSONObject("comprobante").getInt("numero") == 10002,
                    "No quedó guardado el comprobante de viáticos");
            verify(queue.localDrafts(account, accountId).isEmpty(),
                    "Una solicitud registrada sigue apareciendo como borrador");
            queue.synchronize(account, accountId, () -> true);
            verify(attempts.get() == 2, "Se volvió a enviar la solicitud registrada");
        } finally {
            storage.clear();
        }
    }

    private void checkOvertimeQueue(String account, String accountId) throws Exception {
        String id = UUID.randomUUID().toString();
        JSONObject draft = new JSONObject().put("envio", id).put("pendiente", true).put("usuario_id", accountId)
                .put("cliente", "Prueba").put("hora_salida", "19:00").put("hora_llegada", "20:00");
        AtomicInteger attempts = new AtomicInteger();
        PendingOvertime queue = new PendingOvertime(getTargetContext(), local -> {
            JSONObject wire = TicketsApi.overtimePayload(local);
            verify(wire.getString("envio").equals(id) && wire.getString("hora_llegada").equals("20:00"),
                    "Cambió el reporte de horas al reintentar");
            verify(!wire.has("pendiente") && !wire.has("usuario_id"), "Los campos locales llegaron a la solicitud");
            if (attempts.incrementAndGet() == 1) throw new IOException("Red interrumpida");
            return new JSONObject().put("id", 10001);
        });
        OfflineAgenda storage = queue.storage(account);
        try {
            storage.save(draft.put("pendiente", false), Long.MAX_VALUE);
            verify(queue.localDraft(storage, accountId) != null
                    && queue.localDraft(storage, "otra cuenta") == null
                    && queue.synchronize(account, accountId, () -> true) == null
                    && attempts.get() == 0, "Las horas en borrador deben ser visibles solo para su dueño");
            storage.save(draft.put("pendiente", true), Long.MAX_VALUE);
            verify(queue.synchronize(account, "otra cuenta", () -> true) == null && attempts.get() == 0,
                    "Otra cuenta pudo enviar las horas");
            verify(queue.synchronize(account, accountId, () -> true) == null && storage.load().optBoolean("pendiente"),
                    "El corte eliminó el reporte pendiente");
            verify(queue.synchronize(account, accountId, () -> true).getInt("id") == 10001,
                    "El reintento no registró las horas");
            verify(storage.load().getJSONObject("comprobante").getInt("id") == 10001, "No quedó el comprobante");
            verify(queue.localDraft(storage, accountId) == null, "Las horas registradas siguen apareciendo como borrador");
            queue.synchronize(account, accountId, () -> true);
            verify(attempts.get() == 2, "Las horas confirmadas se volvieron a enviar");
        } finally {
            storage.clear();
        }
    }

    private void checkPdfViewer() throws Exception {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        PdfDocument document = new PdfDocument();
        try {
            for (int number = 1; number <= 2; number++) {
                PdfDocument.Page page = document.startPage(new PdfDocument.PageInfo.Builder(200, 300, number).create());
                page.getCanvas().drawColor(android.graphics.Color.WHITE);
                document.finishPage(page);
            }
            document.writeTo(bytes);
        } finally {
            document.close();
        }
        Activity activity = startActivitySync(new Intent(getTargetContext(), MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        AtomicReference<ReportPdfViewer> viewer = new AtomicReference<>();
        try {
            runOnMainSync(() -> {
                viewer.set(new ReportPdfViewer(activity, bytes.toByteArray()));
                activity.setContentView(viewer.get());
            });
            waitForPage(viewer.get(), "Página 1 de 2");
            runOnMainSync(() -> {
                LinearLayout controls = (LinearLayout) viewer.get().getChildAt(1);
                ((Button) controls.getChildAt(1)).performClick();
            });
            waitForPage(viewer.get(), "Página 2 de 2");
        } finally {
            runOnMainSync(activity::finish);
        }
    }

    private void waitForPage(ReportPdfViewer viewer, String expected) throws InterruptedException {
        AtomicReference<String> status = new AtomicReference<>("");
        for (int attempt = 0; attempt < 35; attempt++) {
            runOnMainSync(() -> status.set(((TextView) viewer.getChildAt(0)).getText().toString()));
            if (expected.equals(status.get())) return;
            Thread.sleep(100);
        }
        verify(false, "El visor no mostró " + expected + ": " + status.get());
    }

    private void checkReportQueue(String account, String accountId, String radicado) throws Exception {
        OfflineAgenda storage = new OfflineAgenda(getTargetContext(), PendingReports.filename(account, radicado));
        JSONObject fields = new JSONObject().put("conclusiones", "Revisado sin conexión.");
        JSONObject draft = new JSONObject().put("radicado", radicado).put("usuario_id", accountId)
                .put("version", "base").put("pendiente", true).put("campos", fields).put("accion", "enviar_revision");
        try {
            storage.save(draft, Long.MAX_VALUE);
            AtomicInteger attempts = new AtomicInteger();
            PendingReports reports = new PendingReports(getTargetContext(), (ticket, payload) -> {
                verify(ticket.equals(radicado) && payload.getString("version").equals("base"), "Cambió la versión del informe");
                verify(payload.optString("accion").equals("enviar_revision"), "Se perdió la solicitud de revisión");
                verify(payload.getJSONObject("campos").getString("conclusiones").equals(fields.getString("conclusiones")),
                        "Se perdió el texto del informe");
                if (attempts.incrementAndGet() == 1) throw new IOException("Red interrumpida");
                return new JSONObject().put("version", "guardado").put("campos", fields)
                        .put("estado", "En revisión de dirección").put("editable", false);
            });
            reports.synchronize(account, "otra cuenta", () -> true);
            verify(attempts.get() == 0, "Otra cuenta pudo enviar el informe");
            verify(reports.synchronize(account, accountId, () -> true).isEmpty(), "El corte se reportó como guardado");
            verify(storage.load().getBoolean("pendiente"), "No quedó pendiente el informe");
            verify(reports.synchronize(account, accountId, () -> true).containsKey(radicado), "El informe no se reintentó");
            verify(storage.load().getBoolean("sincronizado"), "No quedó el comprobante del informe");
            verify(!storage.load().getBoolean("editable_servidor"), "El informe en revisión quedó editable");
            reports.synchronize(account, accountId, () -> true);
            verify(attempts.get() == 2, "El informe sincronizado se volvió a enviar");

            storage.save(draft, Long.MAX_VALUE);
            AtomicInteger conflicts = new AtomicInteger();
            PendingReports review = new PendingReports(getTargetContext(), (ticket, payload) -> {
                conflicts.incrementAndGet();
                throw new TicketsApi.ReportRequiresReview("Versión en conflicto");
            });
            review.synchronize(account, accountId, () -> true);
            review.synchronize(account, accountId, () -> true);
            verify(conflicts.get() == 1, "Un informe en conflicto se reintentó automáticamente");
            verify(storage.load().getString("error_envio").equals("Versión en conflicto"), "Se perdió el motivo del conflicto");
        } finally {
            storage.clear();
        }
    }

    private static void verify(boolean condition, String message) {
        if (!condition) throw new IllegalStateException(message);
    }
}
