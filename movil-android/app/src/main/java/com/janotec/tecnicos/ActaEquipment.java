package com.janotec.tecnicos;

import android.content.Context;
import android.text.InputFilter;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

final class ActaEquipment extends LinearLayout {
    static final String[] GROUPS = {"equipos", "utilizados", "retirados", "requeridos"};
    static final String[] FIELDS = {"equipo", "marca", "referencia", "serial", "cantidad", "observaciones",
            "accion", "propiedad", "placa"};
    private static final String[] TITLES = {"Equipos intervenidos", "Materiales utilizados",
            "Equipos retirados", "Materiales requeridos"};
    private static final int LIMIT = 30;
    private final List<Group> groups = new ArrayList<>();

    ActaEquipment(Context context, JSONObject saved) {
        super(context);
        setOrientation(VERTICAL);
        for (int index = 0; index < GROUPS.length; index++) {
            Group group = new Group(context, GROUPS[index], TITLES[index], saved.optJSONArray(GROUPS[index]));
            groups.add(group);
            addView(group);
        }
    }

    JSONObject snapshot() throws JSONException {
        JSONObject content = new JSONObject();
        for (Group group : groups) content.put(group.key, group.snapshot());
        return content;
    }

    private static final class Group extends LinearLayout {
        final String key;
        final LinearLayout entries;
        final Button add;
        final List<Row> rows = new ArrayList<>();

        Group(Context context, String key, String title, JSONArray saved) {
            super(context);
            this.key = key;
            setOrientation(VERTICAL);
            TextView heading = new TextView(context);
            heading.setText(title);
            heading.setTextSize(18);
            addView(heading);
            entries = new LinearLayout(context);
            entries.setOrientation(VERTICAL);
            addView(entries);
            add = new Button(context);
            add.setAllCaps(false);
            add.setText("Agregar a " + title.toLowerCase(java.util.Locale.ROOT));
            add.setOnClickListener(view -> append(new JSONObject()));
            addView(add);
            if (saved != null) {
                for (int index = 0; index < saved.length() && index < LIMIT; index++) {
                    JSONObject row = saved.optJSONObject(index);
                    if (row != null) append(row);
                }
            }
        }

        void append(JSONObject saved) {
            if (rows.size() >= LIMIT) return;
            Row row = new Row(getContext(), key, saved);
            rows.add(row);
            entries.addView(row);
            Button remove = new Button(getContext());
            remove.setAllCaps(false);
            remove.setText("Quitar fila del acta");
            remove.setOnClickListener(view -> {
                rows.remove(row);
                entries.removeView(row);
                add.setEnabled(true);
            });
            row.addView(remove);
            add.setEnabled(rows.size() < LIMIT);
        }

        JSONArray snapshot() throws JSONException {
            JSONArray result = new JSONArray();
            for (Row row : rows) {
                JSONObject values = row.snapshot();
                if (values.length() > 0) result.put(values);
            }
            return result;
        }
    }

    private static final class Row extends LinearLayout {
        final Map<String, EditText> fields = new LinkedHashMap<>();
        final Map<String, Spinner> options = new LinkedHashMap<>();
        final Map<String, String[]> optionValues = new LinkedHashMap<>();

        Row(Context context, String group, JSONObject saved) {
            super(context);
            setOrientation(VERTICAL);
            input("equipo", "Equipo o material", 150, saved);
            input("marca", "Marca", 100, saved);
            input("referencia", "Referencia o modelo", 100, saved);
            if (!group.equals("requeridos")) input("serial", "Serial", 100, saved);
            input("cantidad", "Cantidad", 20, saved);
            input("observaciones", "Observaciones de esta fila", 0, saved);
            if (group.equals("equipos") || group.equals("retirados")) {
                choice("propiedad", new String[]{"Selecciona el propietario", "Del cliente", "De JANOTEC"},
                        new String[]{"", "cliente", "janotec"}, saved);
                input("placa", "Placa de inventario", 40, saved);
            }
            if (group.equals("equipos")) {
                choice("accion", new String[]{"Revisado", "Reparado", "Configurado", "Retirado"},
                        new String[]{"revisado", "reparado", "configurado", "retirado"}, saved);
            }
        }

        private void input(String key, String title, int limit, JSONObject saved) {
            EditText input = new EditText(getContext());
            input.setHint(title);
            input.setSingleLine(limit > 0);
            if (limit > 0) input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(limit)});
            input.setText(saved.optString(key));
            fields.put(key, input);
            addView(input);
        }

        private void choice(String key, String[] labels, String[] values, JSONObject saved) {
            Spinner spinner = new Spinner(getContext());
            ArrayAdapter<String> adapter = new ArrayAdapter<>(getContext(), android.R.layout.simple_spinner_item, labels);
            adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
            spinner.setAdapter(adapter);
            for (int index = 0; index < values.length; index++) {
                if (values[index].equals(saved.optString(key))) spinner.setSelection(index);
            }
            options.put(key, spinner);
            optionValues.put(key, values);
            addView(spinner);
        }

        JSONObject snapshot() throws JSONException {
            JSONObject result = new JSONObject();
            for (Map.Entry<String, EditText> field : fields.entrySet()) {
                String value = field.getValue().getText().toString().trim();
                if (!value.isEmpty()) result.put(field.getKey(), value);
            }
            if (result.length() == 0) return result;
            for (Map.Entry<String, Spinner> option : options.entrySet()) {
                result.put(option.getKey(), optionValues.get(option.getKey())[option.getValue().getSelectedItemPosition()]);
            }
            return result;
        }
    }
}
