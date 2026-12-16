package com.janotec.tecnicos;

import android.content.Context;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;

import java.util.ArrayList;
import java.util.List;
import java.util.function.Consumer;

/**
 * Ubicación del celular en el momento de registrar las horas extras. Pide una lectura fresca al GPS y a la red;
 * si en 25 segundos no llega, usa la última conocida de los últimos 2 minutos o responde null (el registro igual
 * se guarda y queda por validar). Siempre responde una sola vez en el hilo principal.
 */
final class FieldLocation {
    private static final long TIMEOUT_MS = 25_000;
    private static final long RECENT_MS = 120_000;

    private FieldLocation() {
    }

    @SuppressWarnings({"MissingPermission", "deprecation"})
    static void current(Context context, Consumer<Location> done) {
        LocationManager manager = context.getSystemService(LocationManager.class);
        Handler main = new Handler(Looper.getMainLooper());
        boolean[] finished = {false};
        List<Runnable> cancels = new ArrayList<>();
        Location[] best = {null};
        Runnable finish = () -> {
            if (finished[0]) return;
            finished[0] = true;
            for (Runnable cancel : cancels) cancel.run();
            Location result = best[0];
            if (result == null && manager != null) result = recent(manager);
            done.accept(result);
        };
        if (manager == null) {
            main.post(finish);
            return;
        }
        List<String> providers = new ArrayList<>();
        for (String provider : new String[]{LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER}) {
            try {
                if (manager.isProviderEnabled(provider)) providers.add(provider);
            } catch (IllegalArgumentException ignored) {
                // El teléfono no tiene ese proveedor.
            }
        }
        if (providers.isEmpty()) {
            main.post(finish);
            return;
        }
        Consumer<Location> receive = location -> {
            if (location == null || finished[0]) return;
            if (best[0] == null || location.getAccuracy() < best[0].getAccuracy()) best[0] = location;
            if (location.getAccuracy() <= 50 || LocationManager.GPS_PROVIDER.equals(location.getProvider())) finish.run();
        };
        for (String provider : providers) {
            try {
                if (Build.VERSION.SDK_INT >= 30) {
                    CancellationSignal signal = new CancellationSignal();
                    cancels.add(signal::cancel);
                    manager.getCurrentLocation(provider, signal, context.getMainExecutor(), receive);
                } else {
                    LocationListener listener = new LocationListener() {
                        @Override public void onLocationChanged(Location location) {
                            receive.accept(location);
                        }

                        @Override public void onStatusChanged(String name, int status, Bundle extras) {
                        }

                        @Override public void onProviderEnabled(String name) {
                        }

                        @Override public void onProviderDisabled(String name) {
                        }
                    };
                    cancels.add(() -> manager.removeUpdates(listener));
                    manager.requestSingleUpdate(provider, listener, Looper.getMainLooper());
                }
            } catch (SecurityException | IllegalArgumentException ignored) {
                // Sin permiso o proveedor no disponible: se intenta con el siguiente.
            }
        }
        main.postDelayed(finish, TIMEOUT_MS);
    }

    @SuppressWarnings("MissingPermission")
    private static Location recent(LocationManager manager) {
        Location newest = null;
        for (String provider : new String[]{LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER}) {
            try {
                Location last = manager.getLastKnownLocation(provider);
                if (last != null && System.currentTimeMillis() - last.getTime() <= RECENT_MS
                        && (newest == null || last.getTime() > newest.getTime())) newest = last;
            } catch (SecurityException | IllegalArgumentException ignored) {
                // Sin permiso o sin proveedor.
            }
        }
        return newest;
    }
}
