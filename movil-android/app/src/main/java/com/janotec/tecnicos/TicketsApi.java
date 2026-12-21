package com.janotec.tecnicos;

import android.util.Base64;

import org.json.JSONObject;
import org.json.JSONArray;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.CookieManager;
import java.net.CookiePolicy;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.List;
import java.util.Map;

final class TicketsApi {
    static final class ActaRequiresReview extends IOException {
        ActaRequiresReview(String message) {
            super(message);
        }
    }

    static final class ReportRequiresReview extends IOException {
        ReportRequiresReview(String message) {
            super(message);
        }
    }

    static final class OvertimeRequiresReview extends IOException {
        OvertimeRequiresReview(String message) {
            super(message);
        }
    }

    static final class AllowanceRequiresReview extends IOException {
        AllowanceRequiresReview(String message) {
            super(message);
        }
    }

    private static final String BASE = BuildConfig.API_BASE;
    private static final String LOGIN = "/cuenta/ingresar/";
    private final CookieManager cookies = new CookieManager(null, CookiePolicy.ACCEPT_ORIGINAL_SERVER);

    synchronized JSONObject signIn(String username, String password) throws Exception {
        cookies.getCookieStore().removeAll();
        request(LOGIN, null);
        String token = cookies.getCookieStore().getCookies().stream()
                .filter(cookie -> cookie.getName().equals("csrftoken"))
                .map(cookie -> cookie.getValue()).findFirst()
                .orElseThrow(() -> new IOException("El servidor no inició una sesión segura."));
        String form = "username=" + encode(username) + "&password=" + encode(password)
                + "&csrfmiddlewaretoken=" + encode(token);
        request(LOGIN, form);
        if (cookies.getCookieStore().getCookies().stream().noneMatch(cookie -> cookie.getName().equals("sessionid"))) {
            throw new IOException("Revisa el usuario y la contraseña.");
        }
        return visits();
    }

    synchronized JSONObject visits() throws Exception {
        return new JSONObject(request("/api/tecnicos/v1/visitas/", null));
    }

    synchronized JSONObject returnTicket(String radicado, String stage, String reason) throws Exception {
        String form = "tramo=" + encode(stage) + "&motivo=" + encode(reason);
        return new JSONObject(request("/api/tecnicos/v1/visitas/" + encode(radicado) + "/devolver/",
                form.getBytes(StandardCharsets.UTF_8), "application/x-www-form-urlencoded",
                Collections.singletonMap("X-CSRFToken", csrfToken())));
    }

    synchronized JSONObject saveReport(String radicado, JSONObject draft) throws Exception {
        if (!radicado.matches("[A-Za-z0-9-]+")) throw new IOException("Radicado inválido.");
        return new JSONObject(request("/api/tecnicos/v1/informes/" + radicado + "/",
                draft.toString().getBytes(StandardCharsets.UTF_8), "application/json",
                Collections.singletonMap("X-CSRFToken", csrfToken())));
    }

    synchronized JSONObject saveOvertime(JSONObject draft) throws Exception {
        return new JSONObject(request("/api/tecnicos/v1/horas-extras/", overtimePayload(draft).toString().getBytes(StandardCharsets.UTF_8),
                "application/json", Collections.singletonMap("X-CSRFToken", csrfToken())));
    }

    /** Inicio o fin de horas extras tomado en el momento, con su foto y la ubicación del celular. */
    synchronized JSONObject sendOvertimeMoment(JSONObject moment) throws Exception {
        String boundary = "JANOTEC-" + java.util.UUID.randomUUID();
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        for (String name : new String[]{"momento", "envio", "capturado", "rol", "cliente", "reporte", "lat", "lon", "precision"}) {
            String value = moment.optString(name);
            if (!value.isEmpty()) part(body, boundary, name, value);
        }
        String photo = moment.optString("foto");
        if (!photo.isEmpty()) filePart(body, boundary, "foto", "horas.jpg", "image/jpeg", Base64.decode(photo, Base64.DEFAULT));
        write(body, "--" + boundary + "--\r\n");
        return new JSONObject(request("/api/tecnicos/v1/horas-extras/", body.toByteArray(),
                "multipart/form-data; boundary=" + boundary, Collections.singletonMap("X-CSRFToken", csrfToken())));
    }

    private static void filePart(ByteArrayOutputStream body, String boundary, String name, String filename, String type,
                                 byte[] bytes) throws IOException {
        write(body, "--" + boundary + "\r\nContent-Disposition: form-data; name=\"" + name + "\"; filename=\""
                + filename + "\"\r\nContent-Type: " + type + "\r\n\r\n");
        body.write(bytes);
        write(body, "\r\n");
    }

    synchronized JSONObject requestAllowance(JSONObject draft) throws Exception {
        return new JSONObject(request("/api/tecnicos/v1/viaticos/", allowancePayload(draft).toString().getBytes(StandardCharsets.UTF_8),
                "application/json", Collections.singletonMap("X-CSRFToken", csrfToken())));
    }

    static JSONObject allowancePayload(JSONObject draft) throws org.json.JSONException {
        JSONObject payload = new JSONObject();
        for (String name : new String[]{"envio", "radicado", "fecha", "destino", "personas", "detalle"}) {
            payload.put(name, draft.optString(name));
        }
        for (String name : new String[]{"para_tecnicos", "para_sst", "alimentacion", "transporte", "gasolina", "otros"}) {
            payload.put(name, draft.optBoolean(name));
        }
        return payload;
    }

    static JSONObject overtimePayload(JSONObject draft) throws org.json.JSONException {
        JSONObject payload = new JSONObject();
        for (String name : new String[]{"envio", "cliente", "fecha", "hora_salida", "hora_llegada", "rol", "motivo"}) {
            payload.put(name, draft.optString(name));
        }
        return payload;
    }

    synchronized byte[] approvedReportPdf(String radicado, String version) throws IOException {
        if (!radicado.matches("[A-Za-z0-9-]+")) throw new IOException("Radicado inválido.");
        return downloadPdf("/api/tecnicos/v1/informes/" + radicado + "/pdf/?version=" + encode(version));
    }

    synchronized byte[] serviceActPdf(int number) throws IOException {
        if (number <= 0) throw new IOException("Número de acta inválido.");
        return downloadPdf("/historial/" + number + "/pdf/");
    }

    private byte[] downloadPdf(String path) throws IOException {
        URI uri = URI.create(BASE + path);
        HttpURLConnection connection = open(uri);
        try {
            connection.setRequestProperty("Accept", "application/pdf");
            int status = connection.getResponseCode();
            cookies.put(uri, connection.getHeaderFields());
            if (status == 409) throw new IOException("El PDF cambió. Actualiza los tickets para revisar la versión aprobada.");
            if (status == 302 || status == 401 || status == 403) throw new IOException("Revisa tu sesión y permisos para consultar el PDF.");
            if (status != 200 || connection.getContentType() == null || !connection.getContentType().startsWith("application/pdf")) {
                throw new IOException("El PDF no está disponible en JANOTEC.");
            }
            try (InputStream input = connection.getInputStream()) {
                ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                byte[] buffer = new byte[8192];
                for (int count; (count = input.read(buffer)) != -1;) {
                    if (bytes.size() + count > 20 * 1024 * 1024) throw new IOException("El PDF supera los 20 MB permitidos en Android.");
                    bytes.write(buffer, 0, count);
                }
                return bytes.toByteArray();
            }
        } finally {
            connection.disconnect();
        }
    }

    synchronized JSONObject actaCatalog() throws Exception {
        return new JSONObject(request("/api/tecnicos/v1/actas/sin-programar/", null));
    }

    synchronized JSONObject sendActa(String radicado, JSONObject draft) throws Exception {
        if (!radicado.matches("[A-Za-z0-9-]+")) throw new IOException("Radicado inválido.");
        boolean unplanned = radicado.startsWith("SIN-PROGRAMAR-");
        String boundary = "JANOTEC-" + java.util.UUID.randomUUID();
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        if (unplanned) {
            part(body, boundary, "empresa", draft.getString("empresa"));
            part(body, boundary, "sede", draft.getString("sede"));
        }
        for (String name : new String[]{"diagnostico", "observaciones", "recibio", "ciudad", "actividad",
                "sistema", "modalidad", "resultado", "cargo_tecnico", "cargo_recibio", "copia_correo"}) {
            part(body, boundary, name, draft.optString(name));
        }
        for (String name : new String[]{"firma_tecnico", "firma_cliente"}) {
            String signature = draft.optString(name);
            if (!signature.isEmpty()) part(body, boundary, name, "data:image/png;base64," + signature);
        }
        writeEquipment(body, boundary, draft.optJSONObject("relacion_equipos"));
        writeInventory(body, boundary, draft.optJSONObject("consumo_inventario"));
        if (draft.optBoolean("marcar_resuelto")) part(body, boundary, "marcar_resuelto", "on");
        String photo = draft.optString("foto");
        if (!photo.isEmpty()) {
            byte[] bytes = Base64.decode(photo, Base64.DEFAULT);
            String type = draft.optString("foto_tipo", "image/jpeg");
            String extension;
            if ("image/png".equals(type)) extension = "png";
            else if ("image/webp".equals(type)) extension = "webp";
            else { type = "image/jpeg"; extension = "jpg"; }
            filePart(body, boundary, "evidencias_resultado", "evidencia." + extension, type, bytes);
        }
        JSONArray photos = draft.optJSONArray("fotos");
        if (photos != null) for (int index = 0; index < photos.length(); index++) {
            JSONObject item = photos.optJSONObject(index);
            if (item == null || item.optString("datos").isEmpty()) continue;
            String stage = "proceso".equals(item.optString("etapa")) ? "proceso" : "resultado";
            filePart(body, boundary, "evidencias_" + stage, stage + "-" + (index + 1) + ".jpg", "image/jpeg",
                    Base64.decode(item.optString("datos"), Base64.DEFAULT));
        }
        write(body, "--" + boundary + "--\r\n");
        Map<String, String> headers = new java.util.HashMap<>();
        headers.put("X-CSRFToken", csrfToken());
        headers.put("X-Janotec-Envio", draft.getString("envio"));
        headers.put("X-Janotec-Usuario", draft.getString("usuario_id"));
        if (!unplanned) headers.put("X-Janotec-Visita", draft.getString("version"));
        String path = unplanned ? "/api/tecnicos/v1/actas/sin-programar/" : "/ticket/" + radicado + "/acta/";
        return new JSONObject(request(path, body.toByteArray(),
                "multipart/form-data; boundary=" + boundary, headers));
    }

    private String csrfToken() throws IOException {
        return cookies.getCookieStore().getCookies().stream()
                .filter(cookie -> cookie.getName().equals("csrftoken"))
                .map(cookie -> cookie.getValue()).findFirst()
                .orElseThrow(() -> new IOException("Vuelve a ingresar para sincronizar."));
    }

    static void writeInventory(ByteArrayOutputStream body, String boundary, JSONObject inventory) throws IOException {
        if (inventory == null) return;
        JSONArray assets = inventory.optJSONArray("activos");
        if (assets != null) for (int index = 0; index < assets.length(); index++) {
            String id = assets.optString(index);
            if (id.matches("[0-9]+")) part(body, boundary, "usar_activo", id);
        }
        JSONObject supplies = inventory.optJSONObject("insumos");
        if (supplies == null) return;
        for (java.util.Iterator<String> keys = supplies.keys(); keys.hasNext();) {
            String id = keys.next();
            if (id.matches("[0-9]+")) part(body, boundary, "usar_insumo_" + id, supplies.optString(id));
        }
    }

    static void writeEquipment(ByteArrayOutputStream body, String boundary, JSONObject equipment) throws IOException {
        for (String group : ActaEquipment.GROUPS) {
            JSONArray rows = equipment == null ? null : equipment.optJSONArray(group);
            int count = rows == null ? 0 : rows.length();
            part(body, boundary, group + "-TOTAL_FORMS", String.valueOf(count));
            part(body, boundary, group + "-INITIAL_FORMS", "0");
            for (int index = 0; index < count; index++) {
                JSONObject row = rows.optJSONObject(index);
                if (row == null) continue;
                for (String field : ActaEquipment.FIELDS) {
                    if (row.has(field)) part(body, boundary, group + "-" + index + "-" + field, row.optString(field));
                }
            }
        }
    }

    private static void part(ByteArrayOutputStream body, String boundary, String name, String value) throws IOException {
        write(body, "--" + boundary + "\r\nContent-Disposition: form-data; name=\"" + name
                + "\"\r\n\r\n" + value + "\r\n");
    }

    private static void write(ByteArrayOutputStream body, String value) throws IOException {
        body.write(value.getBytes(StandardCharsets.UTF_8));
    }

    synchronized void clearSession() {
        cookies.getCookieStore().removeAll();
    }

    private String request(String path, String form) throws IOException {
        return request(path, form == null ? null : form.getBytes(StandardCharsets.UTF_8),
                "application/x-www-form-urlencoded", Collections.emptyMap());
    }

    private String request(String path, byte[] payload, String contentType, Map<String, String> headers) throws IOException {
        URI uri = URI.create(BASE + path);
        HttpURLConnection connection = open(uri);
        try {
            for (Map.Entry<String, String> header : headers.entrySet()) {
                connection.setRequestProperty(header.getKey(), header.getValue());
            }
            if (payload != null) {
                connection.setRequestMethod("POST");
                connection.setRequestProperty("Content-Type", contentType);
                connection.setRequestProperty("Referer", BASE + LOGIN);
                connection.setDoOutput(true);
                connection.setFixedLengthStreamingMode(payload.length);
                try (var output = connection.getOutputStream()) {
                    output.write(payload);
                }
            } else if (!path.equals(LOGIN)) {
                connection.setRequestProperty("Accept", "application/json");
            }
            int status = connection.getResponseCode();
            cookies.put(uri, connection.getHeaderFields());
            if (!headers.isEmpty() && (status == 409 || status == 422)) {
                try (InputStream input = connection.getErrorStream()) {
                    JSONObject response = new JSONObject(read(input));
                    String detail = response.getString("error");
                    JSONObject fields = response.optJSONObject("campos");
                    if (fields != null) {
                        for (java.util.Iterator<String> keys = fields.keys(); keys.hasNext();) {
                            String name = keys.next();
                            JSONArray errors = fields.optJSONArray(name);
                            if (errors != null && errors.length() > 0) detail += "\n" + name + ": " + errors.optString(0);
                        }
                    }
                    if (path.startsWith("/api/tecnicos/v1/informes/")) throw new ReportRequiresReview(detail);
                    if (path.equals("/api/tecnicos/v1/horas-extras/")) throw new OvertimeRequiresReview(detail);
                    if (path.equals("/api/tecnicos/v1/viaticos/")) throw new AllowanceRequiresReview(detail);
                    if (path.endsWith("/devolver/")) throw new IOException(detail);
                    throw new ActaRequiresReview(detail);
                } catch (org.json.JSONException error) {
                    throw new IOException("El servidor indicó que el borrador requiere revisión.", error);
                }
            }
            if (status == 401) throw new IOException("La sesión venció. Vuelve a ingresar.");
            if (status == 403) throw new IOException("La cuenta no tiene acceso técnico o su sesión venció.");
            if (status == 404) throw new IOException("La conexión de la app con JANOTEC todavía no está publicada.");
            if (status >= 400) {
                if (path.equals(LOGIN)) {
                    throw new IOException("El servidor no pudo procesar el ingreso (HTTP " + status + ").");
                }
                if (path.equals("/api/tecnicos/v1/visitas/")) {
                    throw new IOException("El servidor no pudo cargar la agenda técnica (HTTP " + status + ").");
                }
                throw new IOException("El servidor no pudo completar la solicitud (HTTP " + status + ").");
            }
            if (status >= 300 && path.equals(LOGIN) && payload != null) return "";
            if (status >= 300) throw new IOException("Vuelve a iniciar sesión para continuar.");
            try (InputStream input = connection.getInputStream()) {
                return read(input);
            }
        } finally {
            connection.disconnect();
        }
    }

    private HttpURLConnection open(URI uri) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) uri.toURL().openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(12000);
        connection.setReadTimeout(12000);
        for (Map.Entry<String, List<String>> cookie : cookies.get(uri, Collections.emptyMap()).entrySet()) {
            connection.setRequestProperty(cookie.getKey(), String.join("; ", cookie.getValue()));
        }
        return connection;
    }

    private static String read(InputStream input) throws IOException {
        if (input == null) return "";
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        for (int count; (count = input.read(buffer)) != -1; ) body.write(buffer, 0, count);
        return new String(body.toByteArray(), StandardCharsets.UTF_8);
    }

    private static String encode(String value) throws IOException {
        return URLEncoder.encode(value, "UTF-8");
    }
}
