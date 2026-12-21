package com.janotec.tecnicos;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.net.Uri;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.text.InputType;
import android.util.Base64;
import android.view.View;
import android.widget.Button;
import android.widget.ArrayAdapter;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.ExecutorService;
import java.util.function.Consumer;

public final class MainActivity extends Activity {
    private static final int PICK_EVIDENCE = 21;
    private static final int TAKE_PHOTO = 22;
    private static final int LOCATION_PERMISSION = 31;
    private static final int MAX_ACTA_PHOTOS = 8;
    private Consumer<Uri> evidenceSelection;
    private Consumer<Uri> photoCapture;
    private Consumer<android.location.Location> pendingLocation;
    private final ExecutorService work = Executors.newSingleThreadExecutor();
    private LiveOvertime liveOvertime;
    private static final int BACKGROUND = Color.rgb(245, 247, 245);
    private static final int GREEN = Color.rgb(35, 76, 55);
    private static final int INK = Color.rgb(30, 42, 35);
    private final TicketsApi api = new TicketsApi();
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private JSONObject agenda;
    private OfflineAgenda offline;
    private PendingActas pendingActas;
    private PendingReports pendingReports;
    private PendingOvertime pendingOvertime;
    private PendingAllowances pendingAllowances;
    private ConnectivityManager connectivity;
    private volatile String activeAccountId = "";
    private volatile boolean foreground;
    private boolean synchronizing;
    private Consumer<Map<String, Integer>> refreshOpenDraft;
    private Consumer<Map<String, JSONObject>> refreshOpenReport;
    private Consumer<JSONObject> refreshOpenOvertime;
    private Consumer<Map<String, JSONObject>> refreshOpenAllowance;
    private boolean viewingOffline;
    private LinearLayout content;

    @Override public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(GREEN);
        getWindow().setNavigationBarColor(BACKGROUND);
        offline = new OfflineAgenda(this);
        pendingActas = new PendingActas(this, api::sendActa);
        pendingReports = new PendingReports(this, api::saveReport);
        pendingOvertime = new PendingOvertime(this, api::saveOvertime);
        pendingAllowances = new PendingAllowances(this, api::requestAllowance);
        liveOvertime = new LiveOvertime(this, api::sendOvertimeMoment);
        connectivity = getSystemService(ConnectivityManager.class);
        login();
    }

    private final ConnectivityManager.NetworkCallback connectionCallback = new ConnectivityManager.NetworkCallback() {
        @Override public void onCapabilitiesChanged(Network connection, NetworkCapabilities capabilities) {
            if (capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)) {
                runOnUiThread(() -> synchronizePending());
            }
        }
    };

    @Override protected void onStart() {
        super.onStart();
        foreground = true;
        connectivity.registerDefaultNetworkCallback(connectionCallback);
        synchronizePending();
    }

    @Override protected void onStop() {
        foreground = false;
        connectivity.unregisterNetworkCallback(connectionCallback);
        super.onStop();
    }

    private void synchronizePending() {
        synchronizePending(null);
    }

    private void synchronizePending(TextView feedback) {
        if (feedback != null && synchronizing) {
            feedback.setText("Ya hay una sincronización en curso.");
            return;
        }
        if (!foreground || isDestroyed() || viewingOffline || synchronizing || activeAccountId.isEmpty() || agenda == null) return;
        if (feedback != null) feedback.setText("Reintentando envíos guardados…");
        String id = activeAccountId;
        String account = agenda.optString("cuenta_local");
        Map<String, String> legacyRadicados = new HashMap<>();
        JSONArray tickets = agenda.optJSONArray("visitas");
        if (tickets != null) for (int i = 0; i < tickets.length(); i++) {
            JSONObject ticket = tickets.optJSONObject(i);
            if (ticket == null) continue;
            String radicado = ticket.optString("radicado");
            legacyRadicados.put(PendingActas.filename(account, radicado), radicado);
        }
        synchronizing = true;
        network.execute(() -> {
            Map<String, Integer> receipts = pendingActas.synchronize(account, id, legacyRadicados,
                    () -> foreground && id.equals(activeAccountId));
            Map<String, JSONObject> reports = pendingReports.synchronize(account, id,
                    () -> foreground && id.equals(activeAccountId));
            JSONObject overtime = pendingOvertime.synchronize(account, id,
                    () -> foreground && id.equals(activeAccountId));
            java.util.List<JSONObject> moments = liveOvertime.synchronize(account, id,
                    () -> foreground && id.equals(activeAccountId));
            Map<String, JSONObject> allowances = pendingAllowances.synchronize(account, id,
                    () -> foreground && id.equals(activeAccountId));
            runOnUiThread(() -> {
                synchronizing = false;
                if (isDestroyed() || !foreground || !id.equals(activeAccountId)) return;
                if (feedback != null && feedback.isAttachedToWindow()) {
                    int sent = receipts.size() + reports.size() + allowances.size() + (overtime == null ? 0 : 1);
                    feedback.setText(sent == 0 ? "Este intento no registró envíos. Revisa el estado en cada formulario."
                            : "Envíos registrados en este intento: " + sent);
                }
                if (receipts.size() == 1) {
                    Toast.makeText(this, "Acta N.º " + receipts.values().iterator().next() + " registrada.",
                            Toast.LENGTH_LONG).show();
                } else if (!receipts.isEmpty()) {
                    Toast.makeText(this, receipts.size() + " actas registradas en JANOTEC.", Toast.LENGTH_LONG).show();
                }
                if (refreshOpenDraft != null) refreshOpenDraft.accept(receipts);
                if (!reports.isEmpty()) {
                    JSONArray current = agenda.optJSONArray("visitas");
                    if (current != null) for (int i = 0; i < current.length(); i++) {
                        JSONObject ticket = current.optJSONObject(i);
                        if (ticket == null) continue;
                        JSONObject receipt = reports.get(ticket.optString("radicado"));
                        if (receipt != null) replaceReport(ticket, receipt);
                    }
                    Toast.makeText(this, reports.size() == 1 ? reportReceiptMessage(reports.values().iterator().next())
                            : reports.size() + " informes guardados en JANOTEC.", Toast.LENGTH_LONG).show();
                    if (refreshOpenReport != null) refreshOpenReport.accept(reports);
                }
                if (overtime != null) {
                    addOvertimeReceipt(overtime);
                    Toast.makeText(this, "Horas extras sincronizadas. Quedaron por validar.", Toast.LENGTH_LONG).show();
                }
                if (!moments.isEmpty()) {
                    for (JSONObject receipt : moments) addOvertimeReceipt(receipt);
                    Toast.makeText(this, moments.size() == 1 ? "Horas extras enviadas a JANOTEC."
                            : moments.size() + " registros de horas extras enviados.", Toast.LENGTH_LONG).show();
                }
                if (refreshOpenOvertime != null) refreshOpenOvertime.accept(overtime);
                if (!allowances.isEmpty()) {
                    for (JSONObject receipt : allowances.values()) addAllowanceReceipt(receipt);
                    Toast.makeText(this, allowances.size() == 1 ? "Solicitud de viáticos registrada."
                            : allowances.size() + " solicitudes de viáticos registradas.", Toast.LENGTH_LONG).show();
                }
                if (refreshOpenAllowance != null) refreshOpenAllowance.accept(allowances);
            });
        });
    }

    private void login() {
        activeAccountId = "";
        page("JANOTEC Técnicos", "Ingresa con tu cuenta de JANOTEC Tickets.");
        EditText user = input("Usuario", InputType.TYPE_CLASS_TEXT);
        EditText password = input("Contraseña", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        password.setSaveEnabled(false);
        TextView status = label("", 15, false);
        Button enter = action("Ingresar", () -> { });
        enter.setOnClickListener(view -> {
            String username = user.getText().toString().trim();
            String secret = password.getText().toString();
            if (username.isEmpty() || secret.isEmpty()) {
                status.setText("Escribe tu usuario y tu contraseña.");
                return;
            }
            enter.setEnabled(false);
            status.setText("Ingresando…");
            network.execute(() -> {
                try {
                    JSONObject result = api.signIn(username, secret);
                    result.put("cuenta_local", username);
                    refreshPreparedAgenda(result);
                    runOnUiThread(() -> {
                        if (isDestroyed()) return;
                        password.setText("");
                        agenda = result;
                        viewingOffline = false;
                        activeAccountId = result.optString("usuario_id");
                        schedule(true);
                        synchronizePending();
                    });
                } catch (Exception error) {
                    runOnUiThread(() -> {
                        if (isDestroyed()) return;
                        status.setText(message(error));
                        enter.setEnabled(true);
                    });
                }
            });
        });
        network.execute(() -> {
            try {
                JSONObject saved = offline.load();
                if (saved == null) return;
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    action("Consultar visitas guardadas", () -> {
                        agenda = saved;
                        viewingOffline = true;
                        schedule(true);
                    });
                });
            } catch (Exception error) {
                offline.clear();
            }
        });
    }

    private void visits() {
        visits(false);
    }

    private void visits(boolean refresh) {
        page("Mis visitas", agenda.optString("nombre"));
        navigation();
        TextView status = label("", 15, false);
        Runnable reload = () -> {
            status.setText("Actualizando…");
            String account = agenda.optString("cuenta_local");
            network.execute(() -> {
                try {
                    JSONObject result = api.visits();
                    result.put("cuenta_local", account);
                    refreshPreparedAgenda(result);
                    runOnUiThread(() -> {
                        if (isDestroyed() || !status.isAttachedToWindow()) return;
                        agenda = result;
                        visits();
                    });
                } catch (Exception error) {
                    runOnUiThread(() -> status.setText(message(error)));
                }
            });
        };
        if (!viewingOffline) {
            action("Actualizar", reload);
            if (refresh) reload.run();
        }
        JSONArray items = agenda.optJSONArray("visitas");
        if (items == null || items.length() == 0) label("No tienes visitas abiertas.", 18, false);
        if (items != null && items.length() > 0) {
            EditText search = input("Buscar por radicado, asunto, cliente o sede", InputType.TYPE_CLASS_TEXT);
            Map<Button, String> searchable = new java.util.LinkedHashMap<>();
            Map<Button, TextView> summaries = new HashMap<>();
            for (int index = 0; index < items.length(); index++) {
                JSONObject item = items.optJSONObject(index);
                if (item == null) continue;
                Button ticket = action(item.optString("asunto") + "\n" + item.optString("radicado"), () -> detail(item));
                summaries.put(ticket, label(item.optString("estado") + "  ·  " + item.optString("cliente"), 15, false));
                searchable.put(ticket, normalizeTicketSearch(String.join(" ", item.optString("radicado"),
                        item.optString("asunto"), item.optString("cliente"), item.optString("sede"))));
            }
            TextView empty = label("No hay coincidencias en las visitas disponibles.", 16, false);
            filterRows(search, empty, searchable, summaries);
        }
        if (!viewingOffline) action("Cerrar sesión", this::logout);
    }

    private void filterRows(EditText search, TextView empty, Map<Button, String> searchable,
                            Map<Button, TextView> summaries) {
        empty.setVisibility(View.GONE);
        search.addTextChangedListener(new android.text.TextWatcher() {
            @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence text, int start, int before, int count) {
                String[] terms = normalizeTicketSearch(text.toString()).split("\\s+");
                boolean found = false;
                for (Map.Entry<Button, String> entry : searchable.entrySet()) {
                    boolean visible = java.util.Arrays.stream(terms).allMatch(entry.getValue()::contains);
                    int visibility = visible ? View.VISIBLE : View.GONE;
                    entry.getKey().setVisibility(visibility);
                    TextView summary = summaries.get(entry.getKey());
                    if (summary != null) summary.setVisibility(visibility);
                    found |= visible;
                }
                empty.setVisibility(found ? View.GONE : View.VISIBLE);
            }
            @Override public void afterTextChanged(android.text.Editable text) { }
        });
    }

    private static String normalizeTicketSearch(String text) {
        return java.text.Normalizer.normalize(text, java.text.Normalizer.Form.NFD)
                .replaceAll("\\p{M}+", "").toLowerCase(Locale.ROOT).trim();
    }

    private void refreshPreparedAgenda(JSONObject fresh) {
        try {
            JSONObject saved = offline.load();
            if (saved == null) return;
            String owner = fresh.optString("usuario_id");
            if (owner.isEmpty() || !owner.equals(saved.optString("usuario_id"))) {
                offline.clear();
                return;
            }
            offline.save(fresh);
        } catch (Exception error) {
            offline.clear();
            android.util.Log.w("JanotecAgenda", "No se pudo actualizar la agenda guardada", error);
        }
    }

    private void navigation() {
        if (viewingOffline) label("Copia guardada en este dispositivo · " + agenda.optString("hoy"), 15, true);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        content.addView(row);
        addTab(row, "Mi día", () -> schedule(true));
        addTab(row, "Cronograma", () -> schedule(false));
        addTab(row, "Tickets", this::visits);
        addTab(row, "Informes", this::reports);
        if (agenda.optJSONObject("roles_horas_extras") != null) action("Horas extras", this::overtime);
        if (agenda.optJSONObject("conceptos_viaticos") != null) action("Viáticos", this::allowances);
        if (agenda.optJSONArray("actas_recientes") != null) action("Historial de actas", this::actHistory);
        if (viewingOffline) action("Volver a ingresar", this::login);
    }

    private void actHistory() {
        page("Historial de actas", "Hasta 25 actas recientes disponibles en esta agenda");
        if (agenda.optBoolean("acta_sin_programar")) {
            action("Acta sin visita programada", this::unplannedAct);
            action("Retomar acta guardada", this::unplannedActDrafts);
        }
        JSONArray entries = agenda.optJSONArray("actas_recientes");
        if (entries == null || entries.length() == 0) label("No hay actas disponibles.", 16, false);
        if (entries != null && entries.length() > 0) {
            EditText search = input("Buscar por número, cliente o sede", InputType.TYPE_CLASS_TEXT);
            Map<Button, String> searchable = new java.util.LinkedHashMap<>();
            for (int index = 0; index < entries.length(); index++) {
                JSONObject act = entries.optJSONObject(index);
                if (act == null) continue;
                Button row = action("Acta " + act.optString("numero") + " · " + act.optString("cliente")
                        + "\n" + act.optString("fecha"), () -> actHistoryDetail(act));
                searchable.put(row, normalizeTicketSearch(String.join(" ", act.optString("numero"),
                        act.optString("cliente"), act.optString("sede"))));
            }
            TextView empty = label("No hay actas que coincidan con la búsqueda.", 16, false);
            filterRows(search, empty, searchable, java.util.Collections.emptyMap());
        }
        action("Volver a Mi día", () -> schedule(true));
    }

    private void actHistoryDetail(JSONObject act) {
        page("Acta " + act.optString("numero"), act.optString("fecha") + " · " + act.optString("cliente"));
        detailLine(act.optString("sede"));
        detailLine(act.optString("tecnico"));
        detailLine(act.optString("actividad"));
        detailLine(act.optString("sistema"));
        detailLine(act.optString("resultado"));
        if (!act.optString("diagnostico").isEmpty()) {
            label("Diagnóstico", 18, true);
            detailLine(act.optString("diagnostico"));
        }
        if (!act.optString("observaciones").isEmpty()) {
            label("Observaciones", 18, true);
            detailLine(act.optString("observaciones"));
        }
        int number = act.optInt("numero");
        if (number > 0) action("Ver PDF del acta", () -> {
            String filename = "pdf-acta-" + PendingReports.filename(agenda.optString("cuenta_local"), String.valueOf(number));
            openCachedPdf("PDF del acta", "Acta " + number, filename, String.valueOf(number),
                    () -> api.serviceActPdf(number), () -> actHistoryDetail(act));
        });
        action("Volver al historial", this::actHistory);
    }

    private void addTab(LinearLayout row, String text, Runnable handler) {
        Button button = new Button(this);
        button.setAllCaps(false);
        button.setText(text);
        button.setMinHeight(dp(48));
        button.setOnClickListener(view -> handler.run());
        row.addView(button, new LinearLayout.LayoutParams(0, dp(52), 1));
    }

    private void schedule(boolean today) {
        page(today ? "Mi día" : "Cronograma", today ? agenda.optString("nombre") : "Tus actividades de esta semana");
        navigation();
        if (!viewingOffline && today) {
            TextView message = label("", 15, false);
            action("Preparar visitas para campo", () -> {
                JSONObject current = agenda;
                message.setText("Preparando datos para campo…");
                network.execute(() -> {
                    try {
                        offline.save(current);
                    } catch (Exception error) {
                        runOnUiThread(() -> message.setText("No se pudieron guardar las visitas en el celular."));
                        return;
                    }
                    String feedback = "Visitas guardadas durante tres días en este celular.";
                    if (current.optBoolean("acta_sin_programar")) {
                        try {
                            refreshActCatalog(actCatalogStorage(current));
                            feedback = "Visitas y catálogo de clientes y sedes guardados durante tres días.";
                        } catch (Exception error) {
                            feedback = "Visitas guardadas. No se pudo actualizar el catálogo de clientes y sedes.";
                        }
                    }
                    String result = feedback;
                    runOnUiThread(() -> message.setText(result));
                });
            });
            TextView syncStatus = label("", 15, false);
            action("Reintentar envíos pendientes", () -> synchronizePending(syncStatus));
        }
        JSONArray items = agenda.optJSONArray("cronograma");
        String lastDate = "";
        int count = 0;
        if (items != null) {
            for (int index = 0; index < items.length(); index++) {
                JSONObject item = items.optJSONObject(index);
                if (item == null) continue;
                String day = item.optString("fecha");
                if (today && !day.equals(agenda.optString("hoy"))) continue;
                if (!day.equals(lastDate)) {
                    label(LocalDate.parse(day).format(DateTimeFormatter.ofPattern("EEEE d 'de' MMMM",
                            new Locale("es", "CO"))), 20, true);
                    lastDate = day;
                }
                String time = item.optString("inicio") + " – " + item.optString("fin");
                action(time + "   " + item.optString("cliente"), () -> activityDetail(item, today));
                label(item.optString("actividad"), 16, false);
                count++;
            }
        }
        if (count == 0) label(today ? "No tienes actividades programadas para hoy."
                : "No tienes actividades programadas esta semana.", 17, false);
    }

    private void activityDetail(JSONObject item, boolean today) {
        page(item.optString("cliente"), item.optString("inicio") + " – " + item.optString("fin"));
        detailLine(item.optString("sede"));
        detailLine(item.optString("actividad"));
        detailLine(item.optString("autorizacion"));
        if (!item.optString("insumos").trim().isEmpty()) {
            label("Insumos", 20, true);
            detailLine(item.optString("insumos"));
        }
        String radicado = item.optString("radicado");
        JSONArray tickets = agenda.optJSONArray("visitas");
        if (!radicado.isEmpty() && tickets != null) {
            for (int index = 0; index < tickets.length(); index++) {
                JSONObject ticket = tickets.optJSONObject(index);
                if (ticket != null && radicado.equals(ticket.optString("radicado"))) {
                    action("Ver ticket " + radicado, () -> detail(ticket));
                    break;
                }
            }
        }
        action(today ? "Volver a Mi día" : "Volver al cronograma", () -> schedule(today));
    }

    private void detailLine(String value) {
        if (!value.isEmpty()) label(value, 17, false);
    }

    private void logout() {
        activeAccountId = "";
        agenda = null;
        viewingOffline = false;
        network.execute(() -> {
            api.clearSession();
            offline.clear();
        });
        login();
    }

    private void detail(JSONObject item) {
        page(item.optString("asunto"), item.optString("radicado") + "  ·  " + item.optString("estado"));
        label(item.optString("cliente"), 20, true);
        label(item.optString("sede"), 17, false);
        label(item.optString("direccion"), 17, false);
        label("Descripción", 20, true);
        label(item.optString("descripcion"), 17, false);
        if (agenda.optJSONObject("conceptos_viaticos") != null) action("Solicitar viáticos", () -> allowanceDraft(item));
        if (item.optJSONObject("informe") != null) action("Abrir informe técnico", () -> reportDraft(item));
        if (!agenda.optString("cuenta_local").isEmpty()) {
            action("Abrir borrador de acta", () -> actaDraft(item));
        }
        JSONObject options = item.optJSONObject("devoluciones");
        if (!viewingOffline && options != null && options.length() > 0) {
            action("Devolver ticket", () -> returnTicket(item, options));
        }
        action("Volver a mis visitas", this::visits);
    }

    private void returnTicket(JSONObject ticket, JSONObject options) {
        String radicado = ticket.optString("radicado");
        page("Devolver ticket", radicado);
        java.util.List<String> stages = new java.util.ArrayList<>();
        options.keys().forEachRemaining(stages::add);
        String[] values = stages.toArray(new String[0]);
        String[] labels = stages.stream().map(options::optString).toArray(String[]::new);
        Spinner destination = draftChoice("Área que recibe el ticket", labels, values, values[0]);
        EditText reason = draftField("Qué falta o hay que corregir", "");
        TextView status = label("", 15, false);
        Button send = action("Confirmar devolución", () -> { });
        send.setOnClickListener(view -> {
            String explanation = reason.getText().toString().trim();
            if (explanation.length() < 10) {
                status.setText("Escribe un motivo de al menos 10 caracteres.");
                return;
            }
            String stage = values[destination.getSelectedItemPosition()];
            send.setEnabled(false);
            status.setText("Registrando devolución…");
            network.execute(() -> {
                try {
                    JSONObject receipt = api.returnTicket(radicado, stage, explanation);
                    runOnUiThread(() -> {
                        ticket.remove("devoluciones");
                        if (!status.isAttachedToWindow()) return;
                        page("Ticket devuelto", radicado);
                        detailLine(receipt.optString("destino"));
                        action("Volver a mis visitas", () -> visits(true));
                    });
                } catch (Exception error) {
                    runOnUiThread(() -> {
                        status.setText(message(error));
                        send.setEnabled(true);
                    });
                }
            });
        });
        action("Volver al ticket", () -> detail(ticket));
    }

    private void reports() {
        page("Informes técnicos", "Borradores de tus tickets");
        navigation();
        JSONArray tickets = agenda.optJSONArray("visitas");
        int count = 0;
        if (tickets != null) for (int i = 0; i < tickets.length(); i++) {
            JSONObject item = tickets.optJSONObject(i);
            if (item == null || item.optJSONObject("informe") == null) continue;
            action(item.optString("radicado") + " · " + item.optString("asunto"), () -> reportDraft(item));
            count++;
        }
        if (count == 0) label("No tienes informes disponibles en esta agenda.", 17, false);
    }

    private void overtime() {
        page("Horas extras", "Inicio y fin con foto y ubicación, estés donde estés");
        TextView loading = label("Consultando horas guardadas…", 16, false);
        String account = agenda.optString("cuenta_local");
        OfflineAgenda storage = pendingOvertime.storage(account);
        String accountId = agenda.optString("usuario_id");
        work.execute(() -> {
            java.util.List<JSONObject> moments = liveOvertime.pending(account, accountId);
            JSONObject draft;
            try {
                draft = pendingOvertime.localDraft(storage, accountId);
            } catch (Exception error) {
                draft = null;
            }
            JSONObject saved = draft;
            runOnUiThread(() -> {
                if (isDestroyed() || !loading.isAttachedToWindow()) return;
                content.removeView(loading);
                showOvertimeEntries(saved, moments);
            });
        });
        refreshOpenOvertime = receipt -> overtime();
    }

    /** Horas que empezaron y todavía no tienen fin: las de JANOTEC y los inicios que siguen en el celular. */
    private java.util.List<JSONObject> openOvertime(java.util.List<JSONObject> moments) {
        java.util.Set<String> closing = new java.util.HashSet<>();
        for (JSONObject moment : moments) {
            if (!"fin".equals(moment.optString("momento"))) continue;
            closing.add(moment.optString("envio"));
            if (!moment.optString("reporte").isEmpty()) closing.add("#" + moment.optString("reporte"));
        }
        java.util.List<JSONObject> open = new java.util.ArrayList<>();
        java.util.Set<String> seen = new java.util.HashSet<>();
        JSONArray entries = agenda.optJSONArray("horas_extras");
        if (entries != null) for (int i = 0; i < entries.length(); i++) {
            JSONObject entry = entries.optJSONObject(i);
            if (entry == null || !entry.optBoolean("abierto")) continue;
            String envio = entry.optString("envio");
            seen.add(envio);
            if (closing.contains(envio) || closing.contains("#" + entry.optInt("id"))) continue;
            try {
                JSONObject target = new JSONObject().put("cliente", entry.optString("cliente"))
                        .put("inicio", entry.optString("fecha") + " " + entry.optString("inicio"));
                if (envio.isEmpty()) target.put("reporte", String.valueOf(entry.optInt("id")));
                else target.put("envio", envio);
                open.add(target);
            } catch (org.json.JSONException ignored) {
                // Registro incompleto: no se ofrece cerrarlo aquí.
            }
        }
        for (JSONObject moment : moments) {
            String envio = moment.optString("envio");
            if (!"inicio".equals(moment.optString("momento")) || seen.contains(envio) || closing.contains(envio)) continue;
            try {
                open.add(new JSONObject().put("cliente", moment.optString("cliente")).put("envio", envio)
                        .put("inicio", shortTime(moment.optString("capturado"))));
            } catch (org.json.JSONException ignored) {
                // No debería pasar.
            }
        }
        return open;
    }

    private static String shortTime(String isoDateTime) {
        return isoDateTime.length() >= 16 ? isoDateTime.substring(0, 10) + " " + isoDateTime.substring(11, 16) : isoDateTime;
    }

    private void showOvertimeEntries(JSONObject draft, java.util.List<JSONObject> moments) {
        String account = agenda.optString("cuenta_local");
        if (!moments.isEmpty()) {
            label("Pendientes de enviar", 18, true);
            label("Se guardaron con la hora en que los tomaste y se envían solos cuando haya señal.", 15, false);
        }
        for (JSONObject moment : moments) {
            boolean start = "inicio".equals(moment.optString("momento"));
            String client = moment.optString("cliente");
            label((start ? "Inicio" : "Fin") + " · " + shortTime(moment.optString("capturado"))
                    + (client.isEmpty() ? "" : " · " + client)
                    + (moment.optString("lat").isEmpty() ? " · sin ubicación" : ""), 16, false);
            if (!moment.has("error_envio")) continue;
            label("JANOTEC no lo aceptó: " + moment.optString("error_envio"), 15, true);
            String id = moment.optString("id");
            action("Reintentar envío", () -> work.execute(() -> {
                try {
                    liveOvertime.retry(account, id);
                } catch (Exception ignored) {
                    // Si no se pudo, se sigue mostrando el aviso.
                }
                runOnUiThread(() -> {
                    synchronizePending();
                    overtime();
                });
            }));
            action("Descartar este registro", () -> new android.app.AlertDialog.Builder(this)
                    .setTitle("Descartar registro")
                    .setMessage("Se borrará del celular. Podrás registrarlo después con «Registrar horas ya trabajadas».")
                    .setNegativeButton("Cancelar", null)
                    .setPositiveButton("Descartar", (dialog, button) -> work.execute(() -> {
                        try {
                            liveOvertime.remove(account, id);
                        } catch (Exception ignored) {
                            // Se vuelve a mostrar.
                        }
                        runOnUiThread(this::overtime);
                    })).show());
        }
        java.util.List<JSONObject> open = openOvertime(moments);
        if (!open.isEmpty()) label("En curso", 18, true);
        for (JSONObject target : open) {
            label(target.optString("cliente") + " · desde " + target.optString("inicio"), 16, false);
            action("Registrar fin ahora (foto y ubicación)", () -> liveMoment(target));
        }
        if (open.isEmpty()) action("Iniciar horas extras ahora (foto y ubicación)", () -> liveMoment(null));
        if (draft != null) {
            String state = draft.has("error_envio") ? "Requiere revisión"
                    : draft.optBoolean("pendiente") ? "Pendiente de sincronizar" : "Borrador";
            label("Guardado en este celular", 18, true);
            String client = draft.optString("cliente").trim();
            action((client.isEmpty() ? "Retomar reporte" : client) + "\n" + state, this::overtimeDraft);
        }
        JSONArray entries = agenda.optJSONArray("horas_extras");
        if (entries != null && entries.length() > 0) label("Registradas en JANOTEC", 18, true);
        if (entries != null) for (int index = 0; index < entries.length(); index++) {
            JSONObject entry = entries.optJSONObject(index);
            if (entry == null) continue;
            label(entry.optString("fecha") + " · " + entry.optString("cliente"), 18, true);
            String end = entry.optString("fin");
            label((end.isEmpty() ? "Inicio " + entry.optString("inicio") + " · En curso"
                    : entry.optString("inicio") + " – " + end + " · " + entry.optString("duracion") + " h")
                    + " · " + entry.optString("estado"), 15, false);
        }
        if (draft == null) {
            label("¿Se te olvidó registrarlas en el momento?", 15, false);
            action("Registrar horas ya trabajadas", this::overtimeDraft);
        }
        action("Volver a Mi día", () -> schedule(true));
    }

    /** Inicio (target null) o fin de horas extras en el momento: foto obligatoria, hora y ubicación del celular. */
    private void liveMoment(JSONObject target) {
        boolean start = target == null;
        page(start ? "Iniciar horas extras" : "Terminar horas extras", start
                ? "Toma una foto del lugar donde estás. JANOTEC guarda la hora y tu ubicación."
                : target.optString("cliente") + " · desde " + target.optString("inicio"));
        String account = agenda.optString("cuenta_local");
        String accountId = agenda.optString("usuario_id");
        EditText client = start ? draftField("Cliente o sede", "") : null;
        java.util.List<String> values = new java.util.ArrayList<>();
        Spinner role = null;
        JSONObject roles = agenda.optJSONObject("roles_horas_extras");
        if (start && roles != null) {
            roles.keys().forEachRemaining(values::add);
            String[] labels = new String[values.size()];
            for (int i = 0; i < labels.length; i++) labels[i] = roles.optString(values.get(i));
            role = draftChoice("En esta salida fuiste", labels, values.toArray(new String[0]), "");
        }
        Spinner roleChoice = role;
        label(start ? "Foto del inicio" : "Foto del fin", 17, true);
        TextView photoStatus = label("Todavía no hay foto.", 15, false);
        String[] photo = {""};
        boolean[] busy = {false};
        action("Tomar foto", () -> takePhoto(photoStatus, busy, data -> {
            photo[0] = data;
            photoStatus.setText("Foto lista. Si quieres, tómala de nuevo.");
        }));
        TextView status = label("", 15, false);
        Button register = action(start ? "Registrar inicio ahora" : "Registrar fin ahora", () -> { });
        register.setOnClickListener(view -> {
            if (busy[0]) {
                status.setText("Espera a que termine de prepararse la foto.");
                return;
            }
            if (start && client.getText().toString().trim().isEmpty()) {
                status.setText("Escribe el cliente o la sede.");
                return;
            }
            if (photo[0].isEmpty()) {
                status.setText("Toma la foto antes de registrar.");
                return;
            }
            String captured = java.time.OffsetDateTime.now().withNano(0).toString();
            JSONObject moment;
            try {
                moment = new JSONObject().put("id", java.util.UUID.randomUUID().toString()).put("usuario_id", accountId)
                        .put("momento", start ? "inicio" : "fin").put("capturado", captured).put("foto", photo[0])
                        .put("envio", start || target.optString("envio").isEmpty()
                                ? java.util.UUID.randomUUID().toString() : target.optString("envio"));
                if (start) {
                    moment.put("cliente", client.getText().toString().trim());
                    if (roleChoice != null) moment.put("rol", values.get(roleChoice.getSelectedItemPosition()));
                } else if (!target.optString("reporte").isEmpty()) {
                    moment.put("reporte", target.optString("reporte"));
                }
            } catch (org.json.JSONException error) {
                status.setText("No se pudo preparar el registro.");
                return;
            }
            register.setEnabled(false);
            status.setText("Obteniendo tu ubicación… (hasta 25 segundos)");
            boolean offlineCopy = viewingOffline;
            withLocation(location -> {
                try {
                    if (location != null) {
                        moment.put("lat", String.valueOf(location.getLatitude()))
                                .put("lon", String.valueOf(location.getLongitude()))
                                .put("precision", String.valueOf(Math.round(location.getAccuracy())));
                    }
                } catch (org.json.JSONException ignored) {
                    // Sin ubicación: queda por validar.
                }
                status.setText("Guardando…");
                network.execute(() -> {
                    try {
                        liveOvertime.add(account, moment);
                    } catch (Exception error) {
                        runOnUiThread(() -> {
                            register.setEnabled(true);
                            status.setText("No se pudo guardar en el celular. Vuelve a intentar.");
                        });
                        return;
                    }
                    java.util.List<JSONObject> receipts = offlineCopy ? java.util.Collections.emptyList()
                            : liveOvertime.synchronize(account, accountId, () -> !isDestroyed());
                    boolean sent = liveOvertime.pending(account, accountId).stream()
                            .noneMatch(item -> moment.optString("id").equals(item.optString("id")));
                    runOnUiThread(() -> {
                        if (isDestroyed()) return;
                        for (JSONObject receipt : receipts) addOvertimeReceipt(receipt);
                        showLiveResult(start, moment, sent && !receipts.isEmpty() ? receipts.get(receipts.size() - 1) : null);
                    });
                });
            });
        });
        action("Volver a horas extras", this::overtime);
    }

    private void showLiveResult(boolean start, JSONObject moment, JSONObject receipt) {
        String what = start ? "Inicio" : "Fin";
        if (receipt != null) {
            page(what + " registrado", receipt.optString("fecha") + " · "
                    + (receipt.optBoolean("abierto") ? "En curso" : receipt.optString("estado")));
            label(receipt.optBoolean("abierto") ? "Inicio a las " + receipt.optString("inicio")
                            + ". Al terminar, registra el fin con su foto."
                            : receipt.optString("inicio") + " – " + receipt.optString("fin") + " · "
                            + receipt.optString("duracion") + " h", 17, false);
        } else {
            page(what + " guardado en el celular", "Se enviará solo cuando haya señal.");
            label("Quedó con la hora " + shortTime(moment.optString("capturado")) + ".", 17, false);
        }
        if (moment.optString("lat").isEmpty()) {
            label("No se obtuvo la ubicación (revisa que el GPS esté encendido y que la app tenga permiso). "
                    + "El registro quedará por validar.", 15, true);
        }
        action("Volver a horas extras", this::overtime);
        action("Volver a Mi día", () -> schedule(true));
    }

    private void withLocation(Consumer<android.location.Location> done) {
        String fine = android.Manifest.permission.ACCESS_FINE_LOCATION;
        String coarse = android.Manifest.permission.ACCESS_COARSE_LOCATION;
        if (checkSelfPermission(fine) == android.content.pm.PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(coarse) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            FieldLocation.current(this, done);
            return;
        }
        pendingLocation = done;
        requestPermissions(new String[]{fine, coarse}, LOCATION_PERMISSION);
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request != LOCATION_PERMISSION) return;
        Consumer<android.location.Location> done = pendingLocation;
        pendingLocation = null;
        if (done == null) return;
        boolean granted = false;
        for (int result : results) granted |= result == android.content.pm.PackageManager.PERMISSION_GRANTED;
        if (granted) FieldLocation.current(this, done);
        else done.accept(null);
    }

    private void takePhoto(TextView status, boolean[] busy, Consumer<String> done) {
        if (busy[0]) return;
        photoCapture = uri -> compressPhoto(uri, status, busy, done);
        PhotoProvider.captureFile(this).delete();
        Intent camera = new Intent(android.provider.MediaStore.ACTION_IMAGE_CAPTURE);
        camera.putExtra(android.provider.MediaStore.EXTRA_OUTPUT, PhotoProvider.CAPTURE);
        camera.setClipData(android.content.ClipData.newRawUri("", PhotoProvider.CAPTURE));
        camera.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivityForResult(camera, TAKE_PHOTO);
        } catch (android.content.ActivityNotFoundException error) {
            photoCapture = null;
            status.setText("El teléfono no tiene una app de cámara disponible.");
        }
    }

    private void pickPhoto(TextView status, boolean[] busy, Consumer<String> done) {
        if (busy[0]) return;
        evidenceSelection = uri -> compressPhoto(uri, status, busy, done);
        Intent picker = new Intent(Intent.ACTION_GET_CONTENT);
        picker.setType("image/*");
        try {
            startActivityForResult(picker, PICK_EVIDENCE);
        } catch (android.content.ActivityNotFoundException error) {
            evidenceSelection = null;
            status.setText("El teléfono no tiene un selector de fotos disponible.");
        }
    }

    private void compressPhoto(Uri uri, TextView status, boolean[] busy, Consumer<String> done) {
        busy[0] = true;
        status.setText("Preparando foto…");
        work.execute(() -> {
            try {
                String image = Base64.encodeToString(Photos.compress(getContentResolver(), uri), Base64.NO_WRAP);
                runOnUiThread(() -> {
                    busy[0] = false;
                    done.accept(image);
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    busy[0] = false;
                    status.setText(error instanceof IOException ? error.getMessage() : "No se pudo leer la foto.");
                });
            }
        });
    }

    private void allowances() {
        page("Viáticos", "Tus solicitudes y las de tus visitas programadas");
        TextView loading = label("Consultando solicitudes…", 16, false);
        String account = agenda.optString("cuenta_local");
        String accountId = agenda.optString("usuario_id");
        network.execute(() -> {
            Map<String, JSONObject> drafts = pendingAllowances.localDrafts(account, accountId);
            runOnUiThread(() -> {
                if (isDestroyed() || !loading.isAttachedToWindow()) return;
                content.removeView(loading);
                showAllowances(drafts);
            });
        });
        refreshOpenAllowance = receipts -> allowances();
    }

    private void showAllowances(Map<String, JSONObject> drafts) {
        JSONArray requests = agenda.optJSONArray("viaticos");
        if (!drafts.isEmpty()) label("Guardadas en este celular", 18, true);
        for (Map.Entry<String, JSONObject> entry : drafts.entrySet()) {
            String radicado = entry.getKey();
            JSONObject draft = entry.getValue();
            String destination = draft.optString("destino").trim();
            if (destination.isEmpty()) destination = radicado.isEmpty() ? "Desplazamiento" : radicado;
            String state = draft.has("error_envio") ? "Requiere revisión"
                    : draft.optBoolean("pendiente") ? "Pendiente de sincronizar" : "Borrador";
            action(destination + "\n" + state, () -> allowanceDraft(null, radicado));
        }
        if (requests == null || requests.length() == 0) label("No hay solicitudes registradas en esta agenda.", 16, false);
        else label("Registradas en JANOTEC", 18, true);
        if (requests != null) for (int i = 0; i < requests.length(); i++) {
            JSONObject item = requests.optJSONObject(i);
            if (item == null) continue;
            label(item.optString("numero") + " · " + item.optString("destino"), 18, true);
            label(item.optString("dias") + " · " + item.optString("estado"), 16, false);
            detailLine(item.optString("conceptos"));
            detailLine(item.optString("radicado"));
        }
        if (!drafts.containsKey("")) action("Solicitar viáticos", () -> allowanceDraft(null));
        action("Volver a Mi día", () -> schedule(true));
    }

    private void allowanceDraft(JSONObject ticket) {
        allowanceDraft(ticket, ticket == null ? "" : ticket.optString("radicado"));
    }

    private void allowanceDraft(JSONObject ticket, String radicado) {
        String file = PendingAllowances.filename(agenda.optString("cuenta_local"), radicado);
        OfflineAgenda storage = new OfflineAgenda(this, file);
        page("Solicitar viáticos", radicado.isEmpty() ? "Solicitud de desplazamiento" : radicado);
        TextView status = label("Abriendo solicitud…", 15, false);
        network.execute(() -> {
            try {
                JSONObject saved = storage.load();
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    JSONObject previous = saved == null || saved.has("comprobante") ? new JSONObject() : saved;
                    status.setText(previous.has("error_envio") ? previous.optString("error_envio")
                            : previous.optBoolean("pendiente") ? "Solicitud pendiente de sincronizar." : "");
                    showAllowanceDraft(ticket, radicado, storage, previous, status);
                });
            } catch (Exception error) {
                runOnUiThread(() -> status.setText("No se pudo abrir la solicitud guardada."));
            }
        });
    }

    private void showAllowanceDraft(JSONObject ticket, String radicado, OfflineAgenda storage, JSONObject saved,
                                    TextView status) {
        String suggested = ticket == null ? "" : ticket.optString("cliente")
                + (ticket.optString("sede").isEmpty() ? "" : " · " + ticket.optString("sede"));
        EditText date = timeField("Fecha del desplazamiento (AAAA-MM-DD)",
                saved.optString("fecha", agenda.optString("hoy")));
        EditText destination = draftField("Cliente y sede", saved.optString("destino", suggested));
        EditText personnel = draftField("Quiénes van", saved.optString("personas", agenda.optString("nombre")));
        CheckBox technical = allowanceOption("Personal técnico", saved.optBoolean("para_tecnicos", true));
        CheckBox sst = allowanceOption("Personal SST / SGI", saved.optBoolean("para_sst"));
        JSONObject categories = agenda.optJSONObject("conceptos_viaticos");
        Map<String, CheckBox> concepts = new java.util.LinkedHashMap<>();
        categories.keys().forEachRemaining(key -> concepts.put(key, allowanceOption(categories.optString(key), saved.optBoolean(key))));
        EditText notes = draftField("Detalle u otros conceptos", saved.optString("detalle"));
        notes.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(300)});
        Button save = action("Guardar solicitud en el celular", () -> { });
        Button send = action("Enviar a Financiera", () -> { });
        String id = saved.optString("envio", java.util.UUID.randomUUID().toString());
        boolean offlineCopy = viewingOffline;
        String accountId = agenda.optString("usuario_id");
        if (saved.optBoolean("pendiente")) refreshOpenAllowance = receipts -> {
            JSONObject receipt = receipts.get(radicado);
            if (receipt != null && status.isAttachedToWindow()) showAllowanceReceipt(receipt);
        };
        Consumer<Boolean> persist = submit -> {
            JSONObject draft;
            try {
                draft = new JSONObject().put("envio", id).put("radicado", radicado)
                        .put("pendiente", submit).put("usuario_id", accountId)
                        .put("fecha", date.getText().toString().trim()).put("destino", destination.getText().toString().trim())
                        .put("personas", personnel.getText().toString().trim()).put("detalle", notes.getText().toString().trim())
                        .put("para_tecnicos", technical.isChecked()).put("para_sst", sst.isChecked());
                for (Map.Entry<String, CheckBox> concept : concepts.entrySet()) {
                    draft.put(concept.getKey(), concept.getValue().isChecked());
                }
            } catch (org.json.JSONException error) {
                status.setText("No se pudo preparar la solicitud.");
                return;
            }
            save.setEnabled(false);
            send.setEnabled(false);
            status.setText("Guardando solicitud…");
            network.execute(() -> {
                try {
                    JSONObject current = storage.load();
                    if (current != null && id.equals(current.optString("envio")) && current.has("comprobante")) {
                        JSONObject receipt = current.getJSONObject("comprobante");
                        runOnUiThread(() -> {
                            addAllowanceReceipt(receipt);
                            if (status.isAttachedToWindow()) showAllowanceReceipt(receipt);
                        });
                        return;
                    }
                    storage.save(draft, Long.MAX_VALUE);
                    if (submit && !offlineCopy) {
                        JSONObject receipt = pendingAllowances.register(storage, draft);
                        runOnUiThread(() -> {
                            if (isDestroyed() || !status.isAttachedToWindow()) return;
                            addAllowanceReceipt(receipt);
                            showAllowanceReceipt(receipt);
                        });
                        return;
                    }
                    runOnUiThread(() -> setFormStatus(status, save, send,
                            submit ? "Solicitud pendiente. Inicia sesión al recuperar la conexión."
                                    : "Solicitud guardada en el celular."));
                } catch (TicketsApi.AllowanceRequiresReview error) {
                    String message;
                    try {
                        pendingAllowances.markForReview(storage, draft, error.getMessage());
                        message = "Revisa la solicitud. " + error.getMessage();
                    } catch (Exception storageError) {
                        message = "La solicitud se guardó. No se pudo guardar el aviso de revisión.";
                    }
                    String feedback = message;
                    runOnUiThread(() -> setFormStatus(status, save, send, feedback));
                } catch (Exception error) {
                    runOnUiThread(() -> setFormStatus(status, save, send,
                            "No se completó la operación. " + message(error)));
                }
            });
        };
        save.setOnClickListener(view -> persist.accept(false));
        send.setOnClickListener(view -> {
            new android.app.AlertDialog.Builder(this).setTitle("Solicitar viáticos")
                    .setMessage("JANOTEC registrará la solicitud y avisará a Financiera cuando pueda enviarla.")
                    .setNegativeButton("Cancelar", null)
                    .setPositiveButton("Enviar", (dialog, button) -> persist.accept(true)).show();
        });
        action(ticket == null ? "Volver a viáticos" : "Volver al ticket", ticket == null ? this::allowances : () -> detail(ticket));
    }

    private void addAllowanceReceipt(JSONObject receipt) {
        if (agenda == null) return;
        JSONArray requests = agenda.optJSONArray("viaticos");
        if (requests == null) return;
        String number = receipt.optString("numero");
        for (int index = 0; index < requests.length(); index++) {
            JSONObject item = requests.optJSONObject(index);
            if (item != null && item.optString("numero").equals(number)) return;
        }
        requests.put(receipt);
    }

    private void showAllowanceReceipt(JSONObject receipt) {
        page("Solicitud registrada", receipt.optString("numero") + " · " + receipt.optString("estado"));
        action("Volver a viáticos", this::allowances);
    }

    private CheckBox allowanceOption(String title, boolean checked) {
        CheckBox box = new CheckBox(this);
        box.setText(title);
        box.setChecked(checked);
        content.addView(box);
        return box;
    }

    private void overtimeDraft() {
        OfflineAgenda storage = pendingOvertime.storage(agenda.optString("cuenta_local"));
        String accountId = agenda.optString("usuario_id");
        page("Registrar horas extras", "Escribe las horas reales. El reporte quedará por validar.");
        TextView status = label("Abriendo borrador…", 15, false);
        network.execute(() -> {
            try {
                JSONObject saved = pendingOvertime.localDraft(storage, accountId);
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    JSONObject previous = saved == null ? new JSONObject() : saved;
                    status.setText(previous.has("error_envio") ? previous.optString("error_envio")
                            : previous.optBoolean("pendiente") ? "Horas pendientes de sincronizar." : "");
                    showOvertimeDraft(storage, previous, status);
                });
            } catch (Exception error) {
                runOnUiThread(() -> status.setText("No se pudo abrir el borrador de horas."));
            }
        });
    }

    private void showOvertimeDraft(OfflineAgenda storage, JSONObject saved, TextView status) {
        EditText client = draftField("Cliente o sede", saved.optString("cliente"));
        EditText date = timeField("Fecha de inicio (AAAA-MM-DD)", saved.optString("fecha", agenda.optString("hoy")));
        EditText start = timeField("Hora real de inicio (HH:MM)", saved.optString("hora_salida"));
        EditText end = timeField("Hora real de fin (HH:MM)", saved.optString("hora_llegada"));
        JSONObject roles = agenda.optJSONObject("roles_horas_extras");
        java.util.List<String> values = new java.util.ArrayList<>();
        roles.keys().forEachRemaining(values::add);
        String[] labels = new String[values.size()];
        for (int index = 0; index < labels.length; index++) labels[index] = roles.optString(values.get(index));
        Spinner role = draftChoice("Medio de transporte o rol", labels, values.toArray(new String[0]), saved.optString("rol"));
        EditText reason = draftField("Motivo del registro posterior", saved.optString("motivo"));
        reason.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(500)});
        Button save = action("Guardar horas en el celular", () -> { });
        Button send = action("Guardar y sincronizar horas", () -> { });
        String id = saved.optString("envio", java.util.UUID.randomUUID().toString());
        boolean offlineCopy = viewingOffline;
        String accountId = agenda.optString("usuario_id");
        if (saved.optBoolean("pendiente")) refreshOpenOvertime = receipt -> {
            if (receipt != null && status.isAttachedToWindow()) showOvertimeReceipt(receipt);
        };
        Consumer<Boolean> persist = submit -> {
            JSONObject draft;
            try {
                draft = new JSONObject().put("envio", id)
                        .put("pendiente", submit)
                        .put("usuario_id", accountId)
                        .put("cliente", client.getText().toString().trim())
                        .put("fecha", date.getText().toString().trim())
                        .put("hora_salida", start.getText().toString().trim())
                        .put("hora_llegada", end.getText().toString().trim())
                        .put("rol", values.get(role.getSelectedItemPosition()))
                        .put("motivo", reason.getText().toString().trim());
            } catch (org.json.JSONException error) {
                status.setText("No se pudieron preparar las horas.");
                return;
            }
            save.setEnabled(false);
            send.setEnabled(false);
            status.setText("Guardando horas…");
            network.execute(() -> {
                try {
                    JSONObject current = storage.load();
                    if (current != null && id.equals(current.optString("envio")) && current.has("comprobante")) {
                        JSONObject receipt = current.getJSONObject("comprobante");
                        runOnUiThread(() -> {
                            addOvertimeReceipt(receipt);
                            if (status.isAttachedToWindow()) showOvertimeReceipt(receipt);
                        });
                        return;
                    }
                    storage.save(draft, Long.MAX_VALUE);
                    if (submit && !offlineCopy) {
                        JSONObject receipt = pendingOvertime.register(storage, draft);
                        runOnUiThread(() -> {
                            addOvertimeReceipt(receipt);
                            if (isDestroyed() || !status.isAttachedToWindow()) return;
                            showOvertimeReceipt(receipt);
                        });
                        return;
                    }
                    runOnUiThread(() -> setFormStatus(status, save, send,
                            submit ? "Horas pendientes. Inicia sesión con conexión para sincronizarlas."
                                    : "Borrador guardado en el celular."));
                } catch (TicketsApi.OvertimeRequiresReview error) {
                    String feedback;
                    try {
                        pendingOvertime.markForReview(storage, draft, error.getMessage());
                        feedback = "Revisa las horas registradas. " + error.getMessage();
                    } catch (Exception storageError) {
                        feedback = "No se pudo guardar el aviso de revisión.";
                    }
                    String text = feedback;
                    runOnUiThread(() -> setFormStatus(status, save, send, text));
                } catch (Exception error) {
                    runOnUiThread(() -> setFormStatus(status, save, send,
                            "No se completó la operación. " + message(error)));
                }
            });
        };
        save.setOnClickListener(view -> persist.accept(false));
        send.setOnClickListener(view -> persist.accept(true));
        action("Volver a horas extras", this::overtime);
    }

    private void addOvertimeReceipt(JSONObject receipt) {
        if (agenda == null) return;
        JSONArray entries = agenda.optJSONArray("horas_extras");
        if (entries == null) return;
        int id = receipt.optInt("id");
        for (int i = 0; i < entries.length(); i++) {
            JSONObject entry = entries.optJSONObject(i);
            if (entry != null && entry.optInt("id") == id) {
                try {
                    entries.put(i, receipt); // el fin actualiza el registro que estaba en curso
                } catch (org.json.JSONException ignored) {
                    // Se conserva el registro anterior.
                }
                return;
            }
        }
        entries.put(receipt);
    }

    private void showOvertimeReceipt(JSONObject receipt) {
        page("Horas registradas", receipt.optString("fecha") + " · " + receipt.optString("estado"));
        label(receipt.optString("inicio") + " – " + receipt.optString("fin")
                + " · " + receipt.optString("duracion") + " h", 17, false);
        action("Volver a horas extras", this::overtime);
    }

    private EditText timeField(String title, String value) {
        label(title, 17, true);
        EditText field = input(title, InputType.TYPE_CLASS_DATETIME);
        field.setText(value);
        return field;
    }

    private void setFormStatus(TextView status, Button save, Button send, String feedback) {
        if (isDestroyed() || !status.isAttachedToWindow()) return;
        status.setText(feedback);
        status.announceForAccessibility(feedback);
        save.setEnabled(true);
        send.setEnabled(true);
    }

    private void reportDraft(JSONObject item) {
        JSONObject server = item.optJSONObject("informe");
        if (server == null) {
            reports();
            return;
        }
        String radicado = item.optString("radicado");
        String key = PendingReports.filename(agenda.optString("cuenta_local"), radicado);
        OfflineAgenda storage = new OfflineAgenda(this, key);
        page("Informe técnico", radicado + " · " + server.optString("estado"));
        TextView status = label("Abriendo informe…", 15, false);
        network.execute(() -> {
            try {
                JSONObject saved = storage.load();
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    displayReport(item, server, storage, saved, status);
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    status.setText("No fue posible abrir el borrador guardado.");
                    action("Volver a informes", this::reports);
                });
            }
        });
    }

    private void displayReport(JSONObject item, JSONObject server, OfflineAgenda storage, JSONObject saved,
                               TextView status) {
        JSONObject serverFields = server.optJSONObject("campos");
        boolean savedReceipt = viewingOffline && saved != null && saved.optBoolean("sincronizado");
        boolean editable = savedReceipt ? saved.optBoolean("editable_servidor", server.optBoolean("editable"))
                : server.optBoolean("editable");
        boolean useSaved = saved != null && editable && (viewingOffline || !saved.optBoolean("sincronizado"));
        JSONObject fields = useSaved || savedReceipt ? saved.optJSONObject("campos") : serverFields;
        String serverVersion = server.optString("version");
        String[] version = {useSaved ? saved.optString("version") : serverVersion};
        if (saved != null && saved.has("error_envio")) status.setText("Revisa el informe. " + saved.optString("error_envio"));
        else if (saved != null && saved.optBoolean("pendiente")) status.setText("Informe pendiente de sincronizar.");
        else if (savedReceipt) status.setText(saved.optString("estado_servidor", "Borrador guardado en JANOTEC."));
        else if (saved != null && saved.optBoolean("sincronizado")) status.setText(reportReceiptMessage(server));
        else status.setText(saved == null ? "" : "Este informe tiene un borrador guardado en el celular.");
        if (!editable) label("El estado de este informe permite consultarlo.", 15, false);
        if (useSaved && !viewingOffline && !serverVersion.equals(version[0])) {
            label("JANOTEC tiene una versión más reciente. Compara su contenido antes de sincronizar.", 15, true);
            action("Ver texto de JANOTEC", () -> {
                StringBuilder body = new StringBuilder();
                String[] names = {"destinatario", "asunto", "introduccion", "actividades", "justificacion",
                        "conclusiones", "recomendaciones", "suministros", "servicios", "garantia"};
                if (serverFields != null) for (String name : names) {
                    String value = serverFields.optString(name);
                    if (!value.isEmpty()) body.append(value).append("\n\n");
                }
                new android.app.AlertDialog.Builder(this).setTitle("Versión de JANOTEC")
                        .setMessage(body.toString())
                        .setNegativeButton("Cerrar", null)
                        .setPositiveButton("Conservar mi texto como nueva versión", (dialog, button) -> {
                            version[0] = serverVersion;
                            status.setText("Tu texto se enviará sobre la versión revisada al sincronizar.");
                        }).show();
            });
        }
        ReportEditor editor = new ReportEditor(this, fields == null ? new JSONObject() : fields, editable);
        content.addView(editor);
        if (server.optBoolean("pdf_aprobado")) {
            action("Ver PDF aprobado", () -> openApprovedPdf(item, serverVersion));
        }
        if (server.optBoolean("puede_decidir_revision") && !viewingOffline) {
            showReportDecision(item, serverVersion, status);
        }
        if (server.optBoolean("entregado_cliente")) label("Entregado al cliente", 16, true);
        if (server.optBoolean("pasado_administrativa")) label("Enviado a Administrativa para propuesta", 16, true);
        if (server.optBoolean("puede_entregar_cliente") && !viewingOffline) {
            showReportDelivery(item, serverVersion, status, server.optBoolean("puede_pasar_administrativa"));
        }
        if (editable) {
            Button save = action("Guardar informe en este celular", () -> { });
            Button send = action("Guardar y sincronizar informe", () -> { });
            Button review = server.optBoolean("puede_enviar_revision")
                    ? action("Enviar a revisión de Dirección", () -> { }) : null;
            boolean offlineCopy = viewingOffline;
            String radicado = item.optString("radicado");
            String accountId = agenda.optString("usuario_id");
            refreshOpenReport = receipts -> {
                JSONObject receipt = receipts.get(radicado);
                if (receipt == null) return;
                version[0] = receipt.optString("version");
                if (!receipt.optBoolean("editable")) {
                    reportDraft(item);
                    return;
                }
                status.setText(reportReceiptMessage(receipt));
            };
            Consumer<String> persist = actionName -> {
                boolean submit = !actionName.equals("local");
                JSONObject payload;
                try {
                    payload = new JSONObject().put("version", version[0]).put("campos", editor.snapshot())
                            .put("radicado", radicado).put("usuario_id", accountId).put("pendiente", submit)
                            .put("accion", submit ? actionName : "guardar");
                } catch (org.json.JSONException error) {
                    status.setText("No fue posible preparar el informe.");
                    return;
                }
                status.setText("Guardando informe…");
                save.setEnabled(false);
                send.setEnabled(false);
                if (review != null) review.setEnabled(false);
                network.execute(() -> {
                    String message;
                    JSONObject updated = null;
                    try {
                        storage.save(payload, Long.MAX_VALUE);
                        if (submit && !offlineCopy) {
                            updated = pendingReports.register(storage, payload);
                            message = reportReceiptMessage(updated);
                        } else {
                            message = actionName.equals("enviar_revision") ? "Envío a revisión pendiente. Inicia sesión al reconectar."
                                    : submit ? "Informe pendiente. Inicia sesión al recuperar la conexión."
                                    : "Borrador guardado en este celular.";
                        }
                    } catch (TicketsApi.ReportRequiresReview error) {
                        try {
                            pendingReports.markForReview(storage, payload, error.getMessage());
                            message = "Revisa el informe. " + error.getMessage();
                        } catch (Exception storageError) {
                            message = "El borrador sigue guardado. No se pudo guardar el aviso de revisión.";
                        }
                    } catch (Exception error) {
                        message = "No se completó la operación. " + message(error);
                    }
                    JSONObject result = updated;
                    String feedback = message;
                    runOnUiThread(() -> {
                        if (isDestroyed()) return;
                        if (result != null) {
                            version[0] = result.optString("version");
                            replaceReport(item, result);
                            if (!result.optBoolean("editable") && status.isAttachedToWindow()) {
                                reportDraft(item);
                                return;
                            }
                        }
                        status.setText(feedback);
                        save.setEnabled(true);
                        send.setEnabled(true);
                        if (review != null) review.setEnabled(true);
                        status.announceForAccessibility(feedback);
                    });
                });
            };
            save.setOnClickListener(view -> persist.accept("local"));
            send.setOnClickListener(view -> persist.accept("guardar"));
            if (review != null) review.setOnClickListener(view -> new android.app.AlertDialog.Builder(this)
                    .setTitle("Enviar informe a Dirección")
                    .setMessage("JANOTEC notificará a Dirección y bloqueará la edición al recibir el informe.")
                    .setNegativeButton("Cancelar", null)
                    .setPositiveButton("Enviar a revisión", (dialog, button) -> persist.accept("enviar_revision"))
                    .show());
        }
        action("Volver a informes", this::reports);
    }

    private void openApprovedPdf(JSONObject item, String version) {
        String radicado = item.optString("radicado");
        String filename = "pdf-" + PendingReports.filename(agenda.optString("cuenta_local"), radicado);
        openCachedPdf("PDF aprobado", radicado, filename, version,
                () -> api.approvedReportPdf(radicado, version), () -> reportDraft(item));
    }

    private void openCachedPdf(String title, String reference, String filename, String version,
                               java.util.concurrent.Callable<byte[]> download, Runnable back) {
        OfflineAgenda storage = new OfflineAgenda(this, filename);
        Network active = connectivity.getActiveNetwork();
        NetworkCapabilities capabilities = active == null ? null : connectivity.getNetworkCapabilities(active);
        boolean offlineOnly = viewingOffline || capabilities == null
                || !capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED);
        page(title, reference);
        TextView status = label("Abriendo el documento…", 15, false);
        action("Volver", back);
        network.execute(() -> {
            try {
                byte[] document;
                if (offlineOnly) {
                    JSONObject cached = storage.load();
                    if (cached == null || !version.equals(cached.optString("version"))) {
                        throw new IOException("Conéctate para consultar y guardar esta versión del PDF.");
                    }
                    document = Base64.decode(cached.getString("pdf"), Base64.DEFAULT);
                } else {
                    document = download.call();
                }
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    status.setText(offlineOnly ? "Copia guardada en el celular" : "Documento consultado en JANOTEC");
                    if (!offlineOnly) action("Guardar PDF para consultar sin señal", () -> {
                        status.setText("Guardando PDF…");
                        network.execute(() -> {
                            try {
                                storage.save(new JSONObject().put("version", version)
                                        .put("pdf", Base64.encodeToString(document, Base64.NO_WRAP)));
                                runOnUiThread(() -> status.setText("PDF guardado en el celular durante tres días."));
                            } catch (Exception error) {
                                runOnUiThread(() -> status.setText("No se pudo guardar el PDF en el celular."));
                            }
                        });
                    });
                    content.addView(new ReportPdfViewer(this, document));
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    if (!isDestroyed() && status.isAttachedToWindow()) status.setText(message(error));
                });
            }
        });
    }

    private void showReportDecision(JSONObject item, String version, TextView status) {
        Button approve = action("Aprobar y generar PDF", () -> { });
        Button sendBack = action("Devolver para corrección", () -> { });
        approve.setOnClickListener(view -> new android.app.AlertDialog.Builder(this)
                .setTitle("Aprobar informe")
                .setMessage("JANOTEC generará el PDF definitivo y notificará a coordinación.")
                .setNegativeButton("Cancelar", null)
                .setPositiveButton("Aprobar", (dialog, button) ->
                        submitReportDecision(item, version, "aprobar", "", status, approve, sendBack))
                .show());
        sendBack.setOnClickListener(view -> {
            EditText reason = new EditText(this);
            reason.setHint("Escribe qué debe corregirse");
            reason.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
            reason.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(1000)});
            android.app.AlertDialog dialog = new android.app.AlertDialog.Builder(this)
                    .setTitle("Devolver informe")
                    .setView(reason)
                    .setNegativeButton("Cancelar", null)
                    .setPositiveButton("Devolver", null)
                    .create();
            dialog.setOnShowListener(ignored -> dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE)
                    .setOnClickListener(button -> {
                        String text = reason.getText().toString().trim();
                        if (text.length() < 5) {
                            reason.setError("Escribe al menos cinco caracteres.");
                            return;
                        }
                        dialog.dismiss();
                        submitReportDecision(item, version, "devolver", text, status, approve, sendBack);
                    }));
            dialog.show();
        });
    }

    private void showReportDelivery(JSONObject item, String version, TextView status, boolean canTransfer) {
        Button deliver = action("Entregar informe al cliente", () -> { });
        Button transfer = canTransfer ? action("Pasar a Administrativa para propuesta", () -> { }) : null;
        deliver.setOnClickListener(view -> confirmReportDelivery(item, version, status, deliver, transfer, false));
        if (transfer != null) {
            transfer.setOnClickListener(view -> confirmReportDelivery(item, version, status, transfer, deliver, true));
        }
    }

    private void confirmReportDelivery(JSONObject item, String version, TextView status, Button primary,
                                       Button secondary, boolean administrative) {
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(20), dp(8), dp(20), dp(4));
        TextView description = new TextView(this);
        description.setText(administrative ? "El ticket pasará a Administrativa con el PDF aprobado y los materiales y servicios del informe."
                : "JANOTEC adjuntará el PDF aprobado a la solicitud de " + item.optString("cliente") + " y notificará al cliente.");
        body.addView(description);
        EditText note = new EditText(this);
        note.setHint(administrative ? "Nota para Administrativa (opcional)" : "Nota para el cliente (opcional)");
        note.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        note.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(1000)});
        body.addView(note);
        new android.app.AlertDialog.Builder(this)
                .setTitle(administrative ? "Pasar a Administrativa" : "Entregar informe al cliente")
                .setView(body)
                .setNegativeButton("Cancelar", null)
                .setPositiveButton(administrative ? "Pasar a propuesta" : "Entregar", (dialog, button) -> submitReportDecision(
                        item, version, administrative ? "pasar_administrativa" : "entregar_cliente",
                        note.getText().toString().trim(), status, primary, secondary))
                .show();
    }

    private void submitReportDecision(JSONObject item, String version, String action, String reason,
                                      TextView status, Button primary, Button secondary) {
        status.setText("Confirmando la decisión en JANOTEC…");
        primary.setEnabled(false);
        if (secondary != null) secondary.setEnabled(false);
        network.execute(() -> {
            try {
                JSONObject payload = new JSONObject().put("version", version).put("accion", action).put("motivo", reason);
                JSONObject receipt = api.saveReport(item.optString("radicado"), payload);
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    replaceReport(item, receipt);
                    if (receipt.optBoolean("entregado_cliente") || receipt.optBoolean("pasado_administrativa")) {
                        try {
                            item.put("estado", receipt.getString("estado_ticket"));
                        } catch (org.json.JSONException ignored) { }
                    }
                    String confirmation = switch (action) {
                        case "aprobar" -> "Informe aprobado.";
                        case "entregar_cliente" -> "Informe entregado al cliente.";
                        case "pasar_administrativa" -> "Ticket enviado a Administrativa.";
                        default -> "Informe devuelto a coordinación.";
                    };
                    Toast.makeText(this, confirmation, Toast.LENGTH_LONG).show();
                    reportDraft(item);
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    status.setText("No se confirmó la decisión. " + message(error));
                    primary.setEnabled(true);
                    if (secondary != null) secondary.setEnabled(true);
                    status.announceForAccessibility(status.getText());
                });
            }
        });
    }

    private String reportReceiptMessage(JSONObject report) {
        return report.optBoolean("editable", true) ? "Borrador guardado en JANOTEC."
                : "Informe en JANOTEC · " + report.optString("estado");
    }

    private void replaceReport(JSONObject ticket, JSONObject report) {
        try {
            ticket.put("informe", report);
        } catch (org.json.JSONException ignored) { }
    }

    private void unplannedAct() {
        page("Acta sin visita programada", "Selecciona el cliente y la sede del trabajo");
        TextView status = label("Consultando clientes…", 15, false);
        action("Volver al historial", this::actHistory);
        OfflineAgenda catalog = actCatalogStorage(agenda);
        boolean offlineOnly = viewingOffline;
        network.execute(() -> {
            try {
                JSONObject data = null;
                if (!offlineOnly) {
                    try {
                        data = refreshActCatalog(catalog);
                    } catch (Exception error) {
                        android.util.Log.w("JanotecActas", "No se pudo actualizar el catálogo", error);
                    }
                }
                if (data == null) data = catalog.load();
                JSONArray clients = data == null ? null : data.optJSONArray("clientes");
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    if (clients == null || clients.length() == 0) {
                        status.setText("Conéctate para consultar y guardar el catálogo de clientes.");
                        return;
                    }
                    status.setText("");
                    selectUnplannedSite(clients);
                });
            } catch (Exception error) {
                runOnUiThread(() -> status.setText("No se pudo abrir el catálogo guardado."));
            }
        });
    }

    private OfflineAgenda actCatalogStorage(JSONObject ownerAgenda) {
        return new OfflineAgenda(this, "catalogo-" + PendingActas.filename(
                ownerAgenda.optString("cuenta_local"), ownerAgenda.optString("usuario_id")));
    }

    private JSONObject refreshActCatalog(OfflineAgenda catalog) throws Exception {
        JSONObject data = api.actaCatalog();
        data.getJSONArray("clientes");
        catalog.save(data);
        return data;
    }

    private void unplannedActDrafts() {
        page("Actas guardadas", "Actas sin visita programada de este celular");
        TextView status = label("Consultando borradores…", 15, false);
        action("Volver al historial", this::actHistory);
        String account = agenda.optString("cuenta_local");
        String owner = agenda.optString("usuario_id");
        network.execute(() -> {
            java.util.List<JSONObject> drafts = pendingActas.unplannedDrafts(account, owner);
            runOnUiThread(() -> {
                if (isDestroyed() || !status.isAttachedToWindow()) return;
                status.setText(drafts.isEmpty() ? "No hay borradores guardados." : "");
                for (JSONObject draft : drafts) {
                    String state = draft.has("error_envio") ? "Requiere revisión"
                            : draft.optBoolean("pendiente") ? "Pendiente de sincronizar" : "Borrador";
                    String client = draft.optString("cliente", "Cliente " + draft.optString("empresa"));
                    String site = draft.optString("nombre_sede");
                    action(client + (site.isEmpty() ? "" : " · " + site) + "\n" + state, () -> {
                        try {
                            actaDraft(new JSONObject().put("radicado", draft.optString("radicado"))
                                    .put("empresa", draft.optString("empresa")).put("sede_id", draft.optString("sede"))
                                    .put("version_acta", "sin-programar").put("cliente", client)
                                    .put("nombre_sede", site).put("ciudad", draft.optString("ciudad")));
                        } catch (org.json.JSONException error) {
                            status.setText("No se pudo abrir el borrador.");
                        }
                    });
                }
            });
        });
    }

    private void selectUnplannedSite(JSONArray clients) {
        String[] names = new String[clients.length()];
        for (int index = 0; index < names.length; index++) names[index] = clients.optJSONObject(index).optString("nombre");
        EditText search = input("Buscar cliente o sede", InputType.TYPE_CLASS_TEXT);
        Spinner client = draftChoice("Cliente", names, names, "");
        java.util.List<JSONObject> filtered = new java.util.ArrayList<>();
        java.util.List<String> searchable = new java.util.ArrayList<>();
        for (int index = 0; index < clients.length(); index++) {
            JSONObject company = clients.optJSONObject(index);
            filtered.add(company);
            StringBuilder terms = new StringBuilder(company.optString("nombre"));
            JSONArray sites = company.optJSONArray("sedes");
            if (sites != null) for (int site = 0; site < sites.length(); site++) {
                terms.append(' ').append(sites.optJSONObject(site).optString("nombre"));
            }
            searchable.add(normalizeTicketSearch(terms.toString()));
        }
        TextView status = label("", 15, false);
        Button choose = action("Elegir sede", () -> {
            int selectedClient = client.getSelectedItemPosition();
            if (selectedClient < 0 || selectedClient >= filtered.size()) return;
            JSONObject company = filtered.get(selectedClient);
            JSONArray sites = company.optJSONArray("sedes");
            String[] namesOfSites = new String[(sites == null ? 0 : sites.length()) + 1];
            namesOfSites[0] = "Sin sede específica";
            for (int index = 1; index < namesOfSites.length; index++) {
                namesOfSites[index] = sites.optJSONObject(index - 1).optString("nombre");
            }
            new android.app.AlertDialog.Builder(this).setTitle(company.optString("nombre"))
                    .setItems(namesOfSites, (dialog, selected) -> {
                        JSONObject site = selected == 0 ? new JSONObject() : sites.optJSONObject(selected - 1);
                        String companyId = company.optString("id");
                        String siteId = site.optString("id", "0");
                        try {
                            actaDraft(new JSONObject().put("radicado", "SIN-PROGRAMAR-" + companyId + "-" + siteId)
                                    .put("empresa", companyId).put("sede_id", siteId).put("version_acta", "sin-programar")
                                    .put("cliente", company.optString("nombre")).put("nombre_sede", namesOfSites[selected])
                                    .put("ciudad", site.optString("ciudad", company.optString("ciudad"))));
                        } catch (org.json.JSONException error) {
                            Toast.makeText(this, "No se pudo abrir el acta.", Toast.LENGTH_SHORT).show();
                        }
                    }).setNegativeButton("Cancelar", null).show();
        });
        search.addTextChangedListener(new android.text.TextWatcher() {
            @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence text, int start, int before, int count) {
                String[] words = normalizeTicketSearch(text.toString()).split("\\s+");
                java.util.List<String> matches = new java.util.ArrayList<>();
                filtered.clear();
                for (int index = 0; index < searchable.size(); index++) {
                    if (!java.util.Arrays.stream(words).allMatch(searchable.get(index)::contains)) continue;
                    filtered.add(clients.optJSONObject(index));
                    matches.add(names[index]);
                }
                ArrayAdapter<String> adapter = new ArrayAdapter<>(MainActivity.this,
                        android.R.layout.simple_spinner_item, matches);
                adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
                client.setAdapter(adapter);
                choose.setEnabled(!filtered.isEmpty());
                status.setText(filtered.isEmpty() ? "No hay clientes o sedes que coincidan." : "");
            }
            @Override public void afterTextChanged(android.text.Editable text) { }
        });
    }

    private void backFromAct(JSONObject item) {
        if (item.has("empresa")) actHistory();
        else detail(item);
    }

    private void actaDraft(JSONObject item) {
        String radicado = item.optString("radicado");
        OfflineAgenda storage = new OfflineAgenda(this, PendingActas.filename(agenda.optString("cuenta_local"), radicado));
        page("Borrador de acta", item.has("empresa") ? item.optString("cliente") : radicado + " · " + item.optString("cliente"));
        label("Guarda el trabajo en este dispositivo.", 15, false);
        TextView status = label("Abriendo borrador…", 15, false);
        network.execute(() -> {
            try {
                JSONObject saved = storage.load();
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    status.setText("");
                    showDraft(item, storage, saved == null ? new JSONObject() : saved, status);
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    if (isDestroyed() || !status.isAttachedToWindow()) return;
                    status.setText("No se pudo abrir el borrador guardado.");
                    action("Volver", () -> backFromAct(item));
                });
            }
        });
    }

    private void showDraft(JSONObject item, OfflineAgenda storage, JSONObject saved, TextView status) {
        if (saved.has("numero_acta")) {
            status.setText("Acta N.º " + saved.optString("numero_acta") + " registrada en JANOTEC.");
            if (item.has("empresa")) action("Crear otra acta para esta sede", () -> network.execute(() -> {
                storage.clear();
                runOnUiThread(() -> { if (status.isAttachedToWindow()) actaDraft(item); });
            }));
            action("Volver", () -> backFromAct(item));
            return;
        }
        String version = item.optString("version_acta");
        String accountId = agenda.optString("usuario_id");
        EditText city = draftField("Ciudad", saved.optString("ciudad", item.optString("ciudad")));
        JSONArray activities = agenda.optJSONArray("tipos_acta");
        String[] activityOptions = new String[activities == null || activities.length() == 0 ? 1 : activities.length()];
        for (int i = 0; i < activityOptions.length; i++) {
            activityOptions[i] = activities == null ? "Soporte" : activities.optString(i, "Soporte");
        }
        Spinner activity = draftChoice("Actividad realizada", activityOptions, activityOptions,
                saved.optString("actividad"));
        String[] modalities = {"presencial", "virtual"};
        Spinner modality = draftChoice("Modalidad", new String[]{"Presencial", "Virtual"},
                modalities, saved.optString("modalidad"));
        String[] results = {"", "solucionado", "parcial", "recomendaciones"};
        Spinner result = draftChoice("Resultado", new String[]{"Selecciona un resultado", "Solucionado",
                "Solucionado parcialmente", "Recomendaciones"}, results, saved.optString("resultado"));
        EditText system = draftField("Sistema atendido", saved.optString("sistema"));
        EditText diagnosis = draftField("Diagnóstico", saved.optString("diagnostico"));
        EditText observations = draftField("Trabajo realizado y observaciones", saved.optString("observaciones"));
        EditText receiver = draftField("Representante del cliente", saved.optString("recibio", item.optString("recibio")));
        EditText technicianRole = draftField("Cargo del técnico", saved.optString("cargo_tecnico", agenda.optString("cargo")));
        EditText clientRole = draftField("Cargo del representante", saved.optString("cargo_recibio"));
        EditText emailCopy = draftField("Copia a otros correos (opcional)", saved.optString("copia_correo"));
        CheckBox advance = new CheckBox(this);
        advance.setText("Marcar la visita como ejecutada según el resultado");
        advance.setChecked(saved.optBoolean("marcar_resuelto"));
        if (!item.has("empresa")) content.addView(advance);
        // Foto de versiones anteriores de la app (una sola, sin comprimir): se conserva hasta que la quiten.
        String[] photo = {saved.optString("foto"), saved.optString("foto_tipo")};
        boolean[] readingPhoto = {false};
        JSONArray photos = saved.optJSONArray("fotos") == null ? new JSONArray() : saved.optJSONArray("fotos");
        label("Fotos de evidencia", 17, true);
        label("Hasta " + MAX_ACTA_PHOTOS + " fotos. Se guardan en el celular y se envían con el acta.", 15, false);
        LinearLayout photoList = new LinearLayout(this);
        photoList.setOrientation(LinearLayout.VERTICAL);
        content.addView(photoList);
        TextView photoStatus = label("", 15, false);
        Runnable[] renderPhotos = new Runnable[1];
        renderPhotos[0] = () -> {
            photoList.removeAllViews();
            if (!photo[0].isEmpty()) photoRow(photoList, "Foto adjunta antes", () -> {
                photo[0] = "";
                renderPhotos[0].run();
            });
            for (int index = 0; index < photos.length(); index++) {
                JSONObject shot = photos.optJSONObject(index);
                int position = index;
                photoRow(photoList, "Foto " + (index + 1) + " · " + ("proceso".equals(shot == null ? "" : shot.optString("etapa"))
                        ? "durante el trabajo" : "resultado final"), () -> {
                    photos.remove(position);
                    renderPhotos[0].run();
                });
            }
            photoStatus.setText(photos.length() == 0 && photo[0].isEmpty() ? "Sin fotos adjuntas." : "");
        };
        renderPhotos[0].run();
        String[] stages = {"resultado", "proceso"};
        Spinner stage = draftChoice("La próxima foto es", new String[]{"Del resultado final", "Durante el trabajo"}, stages,
                "resultado");
        Consumer<String> addPhoto = data -> {
            try {
                photos.put(new JSONObject().put("datos", data).put("etapa", stages[stage.getSelectedItemPosition()]));
            } catch (org.json.JSONException error) {
                photoStatus.setText("No se pudo agregar la foto.");
                return;
            }
            renderPhotos[0].run();
            photoStatus.setText("Foto agregada. Guarda el borrador para conservarla.");
        };
        Runnable full = () -> photoStatus.setText("Ya tienes " + MAX_ACTA_PHOTOS + " fotos. Quita una para agregar otra.");
        action("Tomar foto con la cámara", () -> {
            if (photos.length() >= MAX_ACTA_PHOTOS) full.run();
            else takePhoto(photoStatus, readingPhoto, addPhoto);
        });
        action("Elegir foto de la galería", () -> {
            if (photos.length() >= MAX_ACTA_PHOTOS) full.run();
            else pickPhoto(photoStatus, readingPhoto, addPhoto);
        });
        SignaturePad technician = signatureField("Firma del técnico", saved.optString("firma_tecnico"));
        SignaturePad client = signatureField("Firma del cliente", saved.optString("firma_cliente"));
        JSONObject savedEquipment = saved.optJSONObject("relacion_equipos");
        ActaEquipment equipment = new ActaEquipment(this, savedEquipment == null ? new JSONObject() : savedEquipment);
        content.addView(equipment);
        JSONObject savedInventory = saved.optJSONObject("consumo_inventario");
        ActaInventory inventory = new ActaInventory(this, agenda.optJSONObject("inventario"),
                savedInventory == null ? new JSONObject() : savedInventory);
        content.addView(inventory);
        Button save = action("Guardar borrador en este celular", () -> { });
        Button send = action("Guardar y sincronizar acta", () -> { });
        refreshOpenDraft = receipts -> {
            Integer number = receipts.get(item.optString("radicado"));
            if (number != null) showRegisteredActa(item, status, number);
        };
        send.setEnabled(!version.isEmpty() && !accountId.isEmpty());
        if (!send.isEnabled()) label("Actualiza los tickets con conexión para habilitar el envío de esta visita.", 15, false);
        String sendId = saved.optString("envio", java.util.UUID.randomUUID().toString());
        boolean offlineCopy = viewingOffline;
        Consumer<Boolean> persist = submit -> {
            if (readingPhoto[0]) {
                status.setText("Espera a que termine de cargarse la foto.");
                return;
            }
            JSONObject draft;
            try {
                draft = new JSONObject()
                        .put("envio", sendId).put("version", version).put("usuario_id", accountId)
                        .put("radicado", item.optString("radicado"))
                        .put("ciudad", city.getText().toString())
                        .put("actividad", activityOptions[activity.getSelectedItemPosition()])
                        .put("modalidad", modalities[modality.getSelectedItemPosition()])
                        .put("resultado", results[result.getSelectedItemPosition()])
                        .put("sistema", system.getText().toString())
                        .put("diagnostico", diagnosis.getText().toString())
                        .put("observaciones", observations.getText().toString())
                        .put("recibio", receiver.getText().toString())
                        .put("cargo_tecnico", technicianRole.getText().toString())
                        .put("cargo_recibio", clientRole.getText().toString())
                        .put("copia_correo", emailCopy.getText().toString())
                        .put("marcar_resuelto", advance.isChecked())
                        .put("foto", photo[0]).put("foto_tipo", photo[1])
                        .put("fotos", new JSONArray(photos.toString()))
                        .put("relacion_equipos", equipment.snapshot())
                        .put("consumo_inventario", inventory.snapshot(submit))
                        .put("firma_tecnico", technician.encode()).put("firma_cliente", client.encode())
                        .put("pendiente", submit);
                if (item.has("empresa")) {
                    draft.put("empresa", item.optString("empresa")).put("sede", item.optString("sede_id"))
                            .put("cliente", item.optString("cliente")).put("nombre_sede", item.optString("nombre_sede"));
                }
                if (!submit && saved.has("error_envio")) draft.put("error_envio", saved.optString("error_envio"));
            } catch (IllegalArgumentException error) {
                draftStatus(status, save, send, version, accountId, error.getMessage());
                return;
            } catch (org.json.JSONException error) {
                status.setText("No se pudo preparar el borrador.");
                return;
            }
            save.setEnabled(false);
            send.setEnabled(false);
            status.setText("Guardando borrador…");
            network.execute(() -> {
                try {
                    JSONObject current = storage.load();
                    if (current != null && current.has("numero_acta")) {
                        showRegisteredActa(item, status, current.getInt("numero_acta"));
                        return;
                    }
                    storage.save(draft, Long.MAX_VALUE);
                } catch (Exception error) {
                    runOnUiThread(() -> draftStatus(status, save, send, version, accountId,
                            "No se pudo guardar el borrador. Vuelve a intentar."));
                    return;
                }
                if (!submit || offlineCopy) {
                    runOnUiThread(() -> draftStatus(status, save, send, version, accountId,
                            draft.optBoolean("pendiente") ? "Acta pendiente. Inicia sesión con conexión para sincronizar."
                                    : "Borrador guardado en este celular."));
                    return;
                }
                try {
                    int number = pendingActas.register(storage, draft);
                    showRegisteredActa(item, status, number);
                } catch (TicketsApi.ActaRequiresReview error) {
                    try {
                        pendingActas.markForReview(storage, draft, error.getMessage());
                    } catch (Exception storageError) {
                        runOnUiThread(() -> draftStatus(status, save, send, version, accountId,
                                "El borrador sigue guardado. No se pudo guardar el aviso de revisión."));
                        return;
                    }
                    runOnUiThread(() -> draftStatus(status, save, send, version, accountId,
                            "Revisa el acta. " + error.getMessage()));
                } catch (Exception error) {
                    runOnUiThread(() -> draftStatus(status, save, send, version, accountId,
                            "Borrador conservado. " + message(error)));
                }
            });
        };
        save.setOnClickListener(view -> persist.accept(false));
        send.setOnClickListener(view -> persist.accept(true));
        if (saved.has("error_envio")) status.setText("Revisa el acta. " + saved.optString("error_envio"));
        else if (saved.optBoolean("pendiente")) status.setText("Acta pendiente de sincronizar.");
        action("Volver", () -> backFromAct(item));
    }

    private void showRegisteredActa(JSONObject item, TextView status, int number) {
        runOnUiThread(() -> {
            if (!status.isAttachedToWindow()) return;
            page("Acta registrada", "Acta N.º " + number + " · " +
                    item.optString(item.has("empresa") ? "cliente" : "radicado"));
            action("Volver", () -> backFromAct(item));
        });
    }

    private void draftStatus(TextView status, Button save, Button send, String version, String accountId, String text) {
        status.setText(text);
        save.setEnabled(true);
        send.setEnabled(!version.isEmpty() && !accountId.isEmpty());
        status.announceForAccessibility(text);
        status.requestRectangleOnScreen(new android.graphics.Rect(0, 0, status.getWidth(), status.getHeight()));
    }

    private Spinner draftChoice(String title, String[] labels, String[] values, String selected) {
        label(title, 17, true);
        Spinner spinner = new Spinner(this);
        spinner.setContentDescription(title);
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, labels);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spinner.setAdapter(adapter);
        for (int i = 0; i < values.length; i++) {
            if (values[i].equals(selected)) spinner.setSelection(i);
        }
        content.addView(spinner);
        return spinner;
    }

    private SignaturePad signatureField(String title, String saved) {
        label(title, 17, true);
        SignaturePad pad = new SignaturePad(this, saved);
        pad.setContentDescription(title);
        content.addView(pad, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(140)));
        action("Borrar " + title.toLowerCase(Locale.ROOT), pad::clear);
        return pad;
    }

    private void photoRow(LinearLayout list, String text, Runnable remove) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(android.view.Gravity.CENTER_VERTICAL);
        TextView name = new TextView(this);
        name.setText(text);
        name.setTextSize(16);
        name.setTextColor(INK);
        row.addView(name, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        Button quit = new Button(this);
        quit.setAllCaps(false);
        quit.setText("Quitar");
        quit.setOnClickListener(view -> remove.run());
        row.addView(quit);
        list.addView(row);
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == TAKE_PHOTO) {
            Consumer<Uri> captured = photoCapture;
            photoCapture = null;
            java.io.File file = PhotoProvider.captureFile(this);
            if (result == RESULT_OK && captured != null && file.length() > 0) captured.accept(Uri.fromFile(file));
            return;
        }
        if (request != PICK_EVIDENCE) return;
        Consumer<Uri> selected = evidenceSelection;
        evidenceSelection = null;
        if (result == RESULT_OK && selected != null && data != null && data.getData() != null) {
            selected.accept(data.getData());
        }
    }

    private EditText draftField(String title, String value) {
        label(title, 17, true);
        EditText field = input(title, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        field.setSingleLine(false);
        field.setMinLines(2);
        field.setText(value);
        return field;
    }

    private void page(String title, String subtitle) {
        refreshOpenDraft = null;
        refreshOpenReport = null;
        refreshOpenOvertime = null;
        refreshOpenAllowance = null;
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BACKGROUND);
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(24), dp(24), dp(24), dp(32));
        scroll.addView(content);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(0, insets.getSystemWindowInsetTop(), 0, insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(scroll);
        label(title, 30, true);
        label(subtitle, 17, false);
    }

    private TextView label(String text, int size, boolean bold) {
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextSize(size);
        label.setTextColor(INK);
        if (bold) label.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        label.setPadding(0, dp(4), 0, dp(10));
        content.addView(label);
        return label;
    }

    private EditText input(String hint, int type) {
        EditText input = new EditText(this);
        input.setSingleLine();
        input.setHint(hint);
        input.setInputType(type);
        input.setMinHeight(dp(52));
        content.addView(input);
        return input;
    }

    private Button action(String text, Runnable handler) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setMinHeight(dp(52));
        button.setTextColor(Color.WHITE);
        button.setBackgroundTintList(android.content.res.ColorStateList.valueOf(GREEN));
        button.setOnClickListener(view -> handler.run());
        content.addView(button);
        return button;
    }

    private static String message(Exception error) {
        if (error instanceof java.net.SocketTimeoutException || error instanceof java.net.UnknownHostException) {
            return "No se pudo conectar. Revisa la señal y vuelve a intentar.";
        }
        return error instanceof java.io.IOException ? error.getMessage() : "No se pudieron leer las visitas.";
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }

    @Override protected void onDestroy() {
        network.shutdownNow();
        work.shutdownNow();
        super.onDestroy();
    }
}
