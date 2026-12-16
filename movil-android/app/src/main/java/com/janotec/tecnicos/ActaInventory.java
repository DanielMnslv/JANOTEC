package com.janotec.tecnicos;

import android.content.Context;
import android.text.InputFilter;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.Map;

final class ActaInventory extends LinearLayout {
    private final Map<String, CheckBox> assets = new LinkedHashMap<>();
    private final Map<String, EditText> supplies = new LinkedHashMap<>();
    private final Map<String, BigDecimal> available = new LinkedHashMap<>();
    private final LinearLayout items;

    ActaInventory(Context context, JSONObject inventory, JSONObject saved) {
        super(context);
        setOrientation(VERTICAL);
        Button toggle = new Button(context);
        toggle.setText("Inventario asignado");
        toggle.setAllCaps(false);
        addView(toggle);
        items = new LinearLayout(context);
        items.setOrientation(VERTICAL);
        items.setVisibility(saved.length() == 0 ? View.GONE : View.VISIBLE);
        addView(items);
        toggle.setOnClickListener(view -> items.setVisibility(items.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE));

        JSONArray savedAssets = saved.optJSONArray("activos");
        JSONObject savedSupplies = saved.optJSONObject("insumos");
        if (inventory != null) {
            addAssets(inventory.optJSONArray("activos"), savedAssets);
            addSupplies(inventory.optJSONArray("insumos"), savedSupplies);
        }
        if (savedAssets != null) for (int i = 0; i < savedAssets.length(); i++) {
            String id = savedAssets.optString(i);
            if (id.matches("[0-9]+") && !assets.containsKey(id)) addAsset(id, "Activo " + id + " · ya no disponible", true);
        }
        if (savedSupplies != null) savedSupplies.keys().forEachRemaining(id -> {
            if (id.matches("[0-9]+") && !supplies.containsKey(id)) {
                addSupply(id, "Insumo " + id + " · ya no disponible", savedSupplies.optString(id));
            }
        });
        if (assets.isEmpty() && supplies.isEmpty()) {
            label(inventory == null ? "Actualiza los tickets en línea para cargar tu inventario."
                    : "No tienes activos ni insumos asignados.");
        }
    }

    private void addAssets(JSONArray entries, JSONArray selected) {
        if (entries == null) return;
        for (int i = 0; i < entries.length(); i++) {
            JSONObject entry = entries.optJSONObject(i);
            if (entry == null) continue;
            String id = entry.optString("id");
            if (!id.matches("[0-9]+")) continue;
            boolean checked = false;
            if (selected != null) for (int j = 0; j < selected.length(); j++) {
                if (id.equals(selected.optString(j))) checked = true;
            }
            available.put("a" + id, BigDecimal.ONE);
            addAsset(id, entry.optString("placa") + " · " + entry.optString("nombre"), checked);
        }
    }

    private void addSupplies(JSONArray entries, JSONObject saved) {
        if (entries == null) return;
        for (int i = 0; i < entries.length(); i++) {
            JSONObject entry = entries.optJSONObject(i);
            if (entry == null) continue;
            String id = entry.optString("id");
            if (!id.matches("[0-9]+")) continue;
            String balance = entry.optString("saldo");
            try {
                available.put("i" + id, new BigDecimal(balance));
            } catch (NumberFormatException invalid) {
                continue;
            }
            addSupply(id, entry.optString("codigo") + " · " + entry.optString("nombre")
                    + " · Disponible: " + balance + " " + entry.optString("unidad"),
                    saved == null ? "" : saved.optString(id));
        }
    }

    private void addAsset(String id, String text, boolean selected) {
        CheckBox item = new CheckBox(getContext());
        item.setText(text);
        item.setChecked(selected);
        assets.put(id, item);
        items.addView(item);
    }

    private void addSupply(String id, String text, String quantity) {
        label(text);
        EditText input = new EditText(getContext());
        input.setHint("Cantidad utilizada");
        input.setContentDescription("Cantidad utilizada de " + text);
        input.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(18)});
        input.setText(quantity);
        supplies.put(id, input);
        items.addView(input);
    }

    private void label(String text) {
        TextView view = new TextView(getContext());
        view.setText(text);
        items.addView(view);
    }

    JSONObject snapshot(boolean validate) throws JSONException {
        JSONArray chosen = new JSONArray();
        for (Map.Entry<String, CheckBox> asset : assets.entrySet()) {
            if (!asset.getValue().isChecked()) continue;
            if (validate && !available.containsKey("a" + asset.getKey())) {
                throw new IllegalArgumentException("Quita el activo que ya no está disponible: " + asset.getValue().getText());
            }
            chosen.put(asset.getKey());
        }
        JSONObject quantities = new JSONObject();
        for (Map.Entry<String, EditText> supply : supplies.entrySet()) {
            String value = supply.getValue().getText().toString().trim().replace(',', '.');
            if (value.isEmpty()) continue;
            if (validate) {
                BigDecimal limit = available.get("i" + supply.getKey());
                String label = supply.getValue().getContentDescription().toString();
                if (limit == null) throw new IllegalArgumentException("Borra la cantidad del insumo que ya no está disponible: " + label);
                try {
                    BigDecimal quantity = new BigDecimal(value);
                    if (quantity.signum() < 0 || quantity.compareTo(limit) > 0) {
                        throw new IllegalArgumentException(label + ". El máximo disponible es " + limit.toPlainString() + ".");
                    }
                } catch (NumberFormatException invalid) {
                    throw new IllegalArgumentException(label + ". Escribe una cantidad válida.");
                }
            }
            quantities.put(supply.getKey(), value);
        }
        return new JSONObject().put("activos", chosen).put("insumos", quantities);
    }
}
