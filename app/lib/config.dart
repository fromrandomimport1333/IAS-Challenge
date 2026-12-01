/// Settings of the app that the user does not type in.
class AppConfig {
  /// Server address proposed on the login screen the first time (the app then
  /// remembers the last one used). On a real phone, use the laptop's Wi-Fi
  /// address, like http://192.168.1.50:8000; on the Android emulator, the
  /// laptop is http://10.0.2.2:8000.
  static const defaultServer = 'http://localhost:8000';

  /// How often the tab on screen asks the server for fresh data.
  static const refreshEvery = Duration(seconds: 5);

  /// During a meal, the Feeding tab refreshes faster to follow the pulses.
  static const feedingEvery = Duration(seconds: 3);

  /// The server recomputes the forecast once a minute.
  static const forecastEvery = Duration(seconds: 60);

  /// Names of the readings, exactly as the node sends them.
  // [TO CONFIRM] % saturation, as in the report, or mg/L: depends on the DO probe.
  static const dissolvedOxygen = 'do_pct';
  static const temperature = 'temp_c';
  static const ph = 'ph';

  /// The readings shown first on the Live tab, in this order.
  static const mainReadings = [dissolvedOxygen, temperature, ph];

  /// The readings that have a forecast tab (the server's [forecast] quantities).
  static const forecastReadings = [dissolvedOxygen, temperature];

  /// How each reading is named on screen. A reading not listed shows its raw name.
  static const readingNames = {
    dissolvedOxygen: 'Dissolved oxygen',
    temperature: 'Temperature',
    ph: 'pH',
    'humidity': 'Humidity',
  };

  /// Short names, for the forecast selector.
  static const shortNames = {
    dissolvedOxygen: 'DO',
    temperature: 'Temperature',
  };

  /// Decimals shown per reading (1 when not listed).
  static const decimals = {ph: 2};

  /// Override durations offered on the Live tab. Only those the server
  /// accepts (its max_duration_s) are shown.
  static const overrideMinutes = [5, 15, 30, 60];

  static String nameOf(String quantity) => readingNames[quantity] ?? quantity;
  static int decimalsOf(String quantity) => decimals[quantity] ?? 1;
}
