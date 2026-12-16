package com.janotec.tecnicos;

import android.content.Context;
import android.text.InputFilter;
import android.text.InputType;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.LinkedHashMap;
import java.util.Map;

final class ReportEditor extends LinearLayout {
    private final Map<String, EditText> fields = new LinkedHashMap<>();

    ReportEditor(Context context, JSONObject data, boolean editable) {
        super(context);
        setOrientation(VERTICAL);
        field("destinatario", "Destinatario", 250, data, editable);
        field("asunto", "Asunto", 250, data, editable);
        field("introduccion", "Introducción", 0, data, editable);
        field("actividades", "Actividades realizadas", 0, data, editable);
        field("justificacion", "Justificación", 0, data, editable);
        field("conclusiones", "Conclusiones", 0, data, editable);
        field("recomendaciones", "Recomendaciones", 0, data, editable);
        field("suministros", "Equipos y materiales requeridos", 0, data, editable);
        field("servicios", "Servicios requeridos", 0, data, editable);
        field("garantia", "Garantía y vida útil", 0, data, editable);
    }

    private void field(String key, String title, int limit, JSONObject data, boolean editable) {
        TextView label = new TextView(getContext());
        label.setText(title);
        label.setTextSize(16);
        addView(label);
        if (!editable) {
            TextView value = new TextView(getContext());
            value.setText(data.optString(key));
            value.setTextSize(16);
            addView(value);
            return;
        }
        EditText input = new EditText(getContext());
        input.setContentDescription(title);
        input.setInputType(InputType.TYPE_CLASS_TEXT | (limit == 0 ? InputType.TYPE_TEXT_FLAG_MULTI_LINE : 0));
        input.setSingleLine(limit > 0);
        if (limit > 0) input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(limit)});
        else input.setMinLines(2);
        input.setText(data.optString(key));
        fields.put(key, input);
        addView(input);
    }

    JSONObject snapshot() throws JSONException {
        JSONObject data = new JSONObject();
        for (Map.Entry<String, EditText> field : fields.entrySet()) {
            data.put(field.getKey(), field.getValue().getText().toString());
        }
        return data;
    }
}
