"""Laptop server for the connected nursery tank PoC.

It reads the tank's MQTT messages from the broker on Pi B, stores them in
SQLite, forecasts DO and temperature, runs the feeding gate, and serves it all
to the staff mobile app over an HTTP API. It also sends the app's confirmed
commands (overrides, meals) back to the tank node.
"""

__version__ = "2.0.0"
