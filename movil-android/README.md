# JANOTEC Técnicos

Aplicación Android con identificador `com.janotec.tecnicos`. El proyecto se abre directamente
en Android Studio. Para crear el APK de desarrollo use JDK 17 y Android SDK 35 y ejecute
`gradlew.bat assembleDebug` desde esta carpeta.

El primer flujo usa el inicio de sesión de JANOTEC Tickets y presenta las visitas abiertas de
la cuenta técnica. La API correspondiente está en `janotec_tickets/tickets/movil.py` y requiere
publicarse antes de conectar un APK a producción.
