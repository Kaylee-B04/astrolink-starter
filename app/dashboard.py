from datetime import datetime, timezone
from flask import Blueprint, render_template
from flask_login import login_required, current_user
from app.models import Satellite, GroundStation, TelemetryReading, CommandLog
from app.simulator import MIN_SAFE_ALTITUDE_KM

dashboard_bp = Blueprint("dashboard", __name__)

# Alert thresholds.
LOW_FUEL_PCT = 20
LOW_BATTERY_PCT = 30
CRITICAL_BATTERY_PCT = 15


@dashboard_bp.route("/dashboard")
@login_required
def dashboard():
    satellites = Satellite.query.order_by(Satellite.name).all()
    stations = GroundStation.query.order_by(GroundStation.name).all()

    fleet = []
    alerts = []

    for sat in satellites:
        # Most recent health reading for this satellite.
        latest = (TelemetryReading.query
                  .filter_by(satellite_id=sat.id)
                  .order_by(TelemetryReading.timestamp.desc())
                  .first())
        fleet.append({"sat": sat, "latest": latest})

        if sat.status == "deorbiting":
            continue  # out of service, no alerts

        if sat.status == "safe_mode":
            if sat.subscribers_served:
                text = f"{sat.name} is in safe mode: {sat.subscribers_served} customers offline"
            else:
                text = f"{sat.name} is in safe mode"
            alerts.append({"level": "warning", "text": text})

        if sat.fuel_remaining_pct is not None and sat.fuel_remaining_pct < LOW_FUEL_PCT:
            alerts.append({"level": "warning",
                           "text": f"{sat.name} fuel is low ({sat.fuel_remaining_pct}%)"})

        # Launching satellites haven't reached orbit yet, so skip the altitude check.
        if (sat.status != "launching" and sat.orbit_altitude_km is not None
                and sat.orbit_altitude_km < MIN_SAFE_ALTITUDE_KM):
            alerts.append({"level": "critical",
                           "text": f"{sat.name} is below safe altitude ({sat.orbit_altitude_km} km)"})

        if latest and latest.battery_pct is not None and latest.battery_pct < LOW_BATTERY_PCT:
            level = "critical" if latest.battery_pct < CRITICAL_BATTERY_PCT else "warning"
            alerts.append({"level": level,
                           "text": f"{sat.name} battery is low ({latest.battery_pct}%)"})

    for station in stations:
        if station.status == "offline":
            alerts.append({"level": "critical", "text": f"Ground station {station.name} is offline"})
        elif station.status != "online":
            alerts.append({"level": "warning", "text": f"Ground station {station.name} is {station.status}"})

    # Critical alerts first.
    alerts.sort(key=lambda a: 0 if a["level"] == "critical" else 1)

    summary = {
        "total": len(satellites),
        "active": sum(1 for s in satellites if s.status == "active"),
        "attention": sum(1 for s in satellites if s.status in ("safe_mode", "maintenance")),
        "customers": sum(s.subscribers_served or 0 for s in satellites),
        "stations_online": sum(1 for g in stations if g.status == "online"),
        "stations_total": len(stations),
    }

    # Only admins and operators see recent command activity.
    recent_commands = []
    if current_user.role in ("admin", "operator"):
        recent_commands = (CommandLog.query
                           .order_by(CommandLog.timestamp.desc())
                           .limit(5).all())

    return render_template(
        "dashboard.html",
        summary=summary,
        fleet=fleet,
        alerts=alerts,
        stations=stations,
        recent_commands=recent_commands,
        name=current_user.display_name or current_user.username,
        updated=datetime.now(timezone.utc).strftime("%H:%M UTC"),
    )