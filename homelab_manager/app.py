
import html
import json
import logging
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API_URL = os.environ["HOMELAB_API_URL"].rstrip("/")
API_KEY = os.environ["HOMELAB_API_KEY"]

logger = logging.getLogger("homelab-manager-addon")


def api_request(path, method="GET", timeout=330, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "X-API-Key": API_KEY,
        "Accept": "application/json",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = Request(
        API_URL + path,
        data=body,
        headers=headers,
        method=method,
    )

    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")

HA_COMPONENTS = (
    ("home-assistant-os", "Home Assistant OS", "os/info"),
    ("home-assistant-core", "Home Assistant Core", "core/info"),
    ("home-assistant-supervisor", "Home Assistant Supervisor", "supervisor/info"),
)


def supervisor_devices():
    checked = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    devices = []

    for device_id, label, endpoint in HA_COMPONENTS:
        if not SUPERVISOR_TOKEN:
            message = "Chybí SUPERVISOR_TOKEN; ověř oprávnění Supervisor API v konfiguraci doplňku."
            devices.append({
                "id": device_id,
                "os": label,
                "checked": checked,
                "update_count": 0,
                "packages": [message],
                "error": True,
            })
            continue

        try:
            request = Request(
                "http://supervisor/" + endpoint,
                headers={
                    "Authorization": "Bearer " + SUPERVISOR_TOKEN,
                    "Accept": "application/json",
                },
                method="GET",
            )
            with urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))

            if isinstance(payload, dict) and payload.get("result") == "error":
                raise ValueError("Supervisor API returned an error")

            info = payload.get("data", payload) if isinstance(payload, dict) else {}
            if not isinstance(info, dict):
                raise ValueError("Unexpected Supervisor API response")

            version = str(info.get("version") or "neznámá")
            latest = str(info.get("version_latest") or "neznámá")
            update_available = bool(info.get("update_available", False))
            packages = (
                [f"Aktualizace dostupná: {version} → {latest}"]
                if update_available
                else []
            )

            devices.append({
                "id": device_id,
                "os": f"{label} {version}",
                "version": version,
                "version_latest": latest,
                "checked": checked,
                "update_count": 1 if update_available else 0,
                "packages": packages,
            })
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            message = f"Nepodařilo se načíst informace ({type(exc).__name__})."
            devices.append({
                "id": device_id,
                "os": label,
                "checked": checked,
                "update_count": 0,
                "packages": [message],
                "error": True,
            })

    return devices



def render_proxmox_maintenance_card(data):
    if not isinstance(data, dict):
        return ""

    if not data.get("enabled"):
        return ""

    active = data.get("active_job") or {}
    last = data.get("last_job") or {}
    job = active or last
    job_id = str(job.get("job_id") or "")
    status = str(job.get("status") or "")
    message = html.escape(str(job.get("message") or ""))
    status_labels = {
        "queued": "Ve frontě",
        "preflight": "Kontrola",
        "backup": "Zálohování",
        "updating": "Instalace aktualizací",
        "awaiting_reboot": "Čeká na restart",
        "scheduling_reboot": "Plánování restartu",
        "reboot_scheduled": "Restart naplánován",
        "verifying": "Ověřování po restartu",
        "completed": "Dokončeno",
        "failed": "Selhalo",
        "verification_failed": "Ověření selhalo",
        "reboot_schedule_failed": "Restart se nepodařilo naplánovat",
    }
    label = html.escape(status_labels.get(status, status or "Zatím nespouštěno"))

    if active and re.fullmatch(r"[0-9a-f]{32}", job_id):
        action_html = (
            f"<a class='button' href='proxmox-maintenance-status?job_id={job_id}'>"
            "Zobrazit průběh údržby</a>"
        )
    else:
        action_html = (
            "<form method='post' action='proxmox-maintenance/start' "
            "onsubmit='return confirmProxmoxMaintenanceStart()'>"
            "<button type='submit'>Zálohovat a aktualizovat Proxmox</button>"
            "</form>"
        )

    detail_html = (
        f"<p class='muted'>{label}</p><p>{message}</p>"
        if job else
        "<p class='muted'>Zatím nebyla spuštěna žádná údržba.</p>"
    )
    if status == "awaiting_reboot" and re.fullmatch(r"[0-9a-f]{32}", job_id):
        detail_html += "<p><strong>Aktualizace hotová. Restart vyžaduje samostatné schválení.</strong></p>"

    return f"""
<section class="card">
  <h2>Proxmox VE · bezpečná údržba</h2>
  <p>Nejprve se zálohují LXC 103 a Home Assistant VM 104. Poté se nainstalují aktualizace bez automatického restartu.</p>
  {detail_html}
  {action_html}
</section>
"""


def render_proxmox_maintenance_page(job_id, error=None):
    if not re.fullmatch(r"[0-9a-f]{32}", str(job_id)):
        raise ValueError("Neplatné ID úlohy Proxmoxu.")
    error_html = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    page = """<!doctype html>
<html lang="cs">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Údržba Proxmoxu · Homelab Manager</title>
<style>
:root { color-scheme:light dark; --border:#8885; --panel:#8881; --blue:#287ac2; --green:#2e9d58; --red:#d64545; --orange:#b7791f; }
body { font-family:Arial,sans-serif; margin:20px; color:var(--primary-text-color,inherit); background:var(--primary-background-color,transparent); }
main { max-width:1100px; margin:0 auto; }
.card { border:1px solid var(--border); border-radius:12px; padding:18px; background:var(--card-background-color,var(--panel)); margin:16px 0; }
header,.toolbar { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
#job-status { font-weight:700; padding:6px 10px; border-radius:20px; background:var(--panel); }
#job-status.running,#job-status.preflight,#job-status.backup,#job-status.updating,#job-status.verifying,#job-status.queued { color:var(--blue); }
#job-status.awaiting_reboot { color:var(--orange); }
#job-status.completed { color:var(--green); }
#job-status.failed,#job-status.verification_failed,#job-status.reboot_schedule_failed { color:var(--red); }
button,.button { display:inline-block; background:var(--blue); color:white; border:0; border-radius:8px; padding:11px 16px; font-size:1em; text-decoration:none; cursor:pointer; }
button:disabled { opacity:.5; cursor:wait; }
.secondary { color:var(--primary-text-color,inherit); }
.muted,small { opacity:.7; }
.error { color:var(--red); }
#terminal { background:#101820; color:#d1d5db; border-radius:10px; padding:16px; min-height:260px; max-height:60vh; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; font:13px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace; }
#reboot-panel { border:1px solid var(--orange); border-radius:10px; padding:16px; margin:16px 0; }
</style>
</head>
<body><main>
<header>
  <div><h1>Údržba Proxmoxu</h1><p class="muted">pve-main · záloha → aktualizace → samostatné schválení restartu</p></div>
  <span id="job-status" class="queued">Načítám stav…</span>
</header>
<section class="card">
  <p id="job-message">Načítám stav úlohy…</p>
  <p class="muted" id="connection-message">Stav se obnovuje automaticky.</p>
  <div id="reboot-panel" hidden>
    <h2>Aktualizace dokončena – restart je nutný</h2>
    <p>Restart zatím neproběhl. Po potvrzení se Proxmox nejprve pokusí korektně vypnout LXC 103 a VM 104. Pokud se některý host nevypne, Proxmox se nerestartuje.</p>
    <button id="approve-reboot" type="button">Schválit restart Proxmoxu</button>
  </div>
</section>
<pre id="terminal" aria-live="polite">Čekám na výstup Ansible…</pre>
<div class="toolbar">
  <p class="muted">Při restartu může být Home Assistant i řídicí API dočasně nedostupné. Stránka se bude automaticky znovu připojovat.</p>
  <a class="button secondary" href="./">Zpět na přehled</a>
</div>
__ERROR_HTML__
</main>
<script>
const jobId = __JOB_ID__;
const appBase = new URL('.', window.location.href);
const statusEl = document.getElementById('job-status');
const messageEl = document.getElementById('job-message');
const connectionEl = document.getElementById('connection-message');
const terminalEl = document.getElementById('terminal');
const rebootPanel = document.getElementById('reboot-panel');
const rebootButton = document.getElementById('approve-reboot');
const labels = {
  queued:'Ve frontě', preflight:'Kontrola', backup:'Zálohování', updating:'Aktualizace',
  awaiting_reboot:'Čeká na restart', scheduling_reboot:'Plánování restartu',
  reboot_scheduled:'Restart naplánován', verifying:'Ověřování po restartu',
  completed:'Dokončeno', failed:'Selhalo',
  verification_failed:'Ověření selhalo', reboot_schedule_failed:'Restart se nepodařilo naplánovat'
};
const terminalStates = ['completed','failed','verification_failed','reboot_schedule_failed'];
let pollTimer = null;

async function pollMaintenanceJob() {
  try {
    const url = new URL('proxmox-maintenance-job?job_id=' + encodeURIComponent(jobId), appBase);
    const response = await fetch(url, {cache:'no-store'});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Stav úlohy není dostupný.');
    statusEl.textContent = labels[data.status] || data.status || 'Neznámý stav';
    statusEl.className = data.status || '';
    messageEl.textContent = data.message || '';
    connectionEl.textContent = data.zerotier_status
      ? 'ZeroTier v management LXC: ' + data.zerotier_status + ' (informativní kontrola)'
      : 'Poslední aktualizace stavu: ' + new Date().toLocaleTimeString();
    terminalEl.textContent = data.output || 'Zatím není k dispozici výstup Ansible.';
    rebootPanel.hidden = !(data.status === 'awaiting_reboot' && data.requires_reboot === true);
    rebootButton.disabled = false;

    if (terminalStates.includes(data.status)) {
      connectionEl.textContent += ' · Úloha je dokončena.';
      return;
    }
    const delay = data.status === 'awaiting_reboot' ? 10000 : 5000;
    pollTimer = window.setTimeout(pollMaintenanceJob, delay);
  } catch (error) {
    statusEl.textContent = 'Čekám na dostupnost řadiče';
    statusEl.className = 'verifying';
    messageEl.textContent = 'Proxmox, Home Assistant nebo řídicí LXC se mohou právě restartovat. Automaticky zkouším spojení obnovit.';
    connectionEl.textContent = 'Poslední chyba: ' + error.message;
    pollTimer = window.setTimeout(pollMaintenanceJob, 5000);
  }
}

rebootButton.addEventListener('click', async () => {
  if (!window.confirm('Opravdu schválit restart Proxmoxu? LXC 103 a VM 104 budou nejprve korektně vypnuty. Pokud se některý z nich nevypne, restart hostitele se neprovede.')) return;
  rebootButton.disabled = true;
  try {
    const response = await fetch(new URL('proxmox-maintenance/reboot', appBase), {
      method:'POST',
      headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams({job_id:jobId})
    });
    if (!response.ok) {
      let detail = 'Schválení restartu se nepodařilo.';
      try { const payload = await response.json(); detail = payload.error || payload.detail || detail; } catch (_) {}
      throw new Error(detail);
    }
    const html = await response.text();
    document.open(); document.write(html); document.close();
  } catch (error) {
    messageEl.textContent = error.message;
    rebootButton.disabled = false;
    pollMaintenanceJob();
  }
});

if (jobId === "00000000000000000000000000000000") {
  statusEl.textContent = 'Chyba';
  statusEl.className = 'failed';
  connectionEl.textContent = 'Úlohu se nepodařilo spustit nebo otevřít.';
} else {
  pollMaintenanceJob();
}
</script>
</body></html>"""
    return page.replace("__JOB_ID__", json.dumps(job_id)).replace("__ERROR_HTML__", error_html)

def render_page(devices, error=None, notice=None, system_filter="all", proxmox_maintenance=None):
    total_updates = sum(
        int(device.get("update_count", 0)) for device in devices
    )
    devices_with_updates = sum(
        1 for device in devices
        if int(device.get("update_count", 0)) > 0 and not device.get("error")
    )
    device_errors = sum(1 for device in devices if device.get("error"))

    def device_system(device):
        os_name = str(device.get("os", "")).lower()
        device_id = str(device.get("id", "")).lower()

        if "openwrt" in os_name:
            return "openwrt"
        if "proxmox" in os_name or "pve" in device_id:
            return "proxmox"
        if "debian" in os_name:
            return "debian"
        if "home assistant" in os_name or any(
            name in device_id for name in ("homeassistant", "home-assistant")
        ):
            return "homeassistant"
        return "other"

    filtered_devices = [
        device for device in devices
        if system_filter == "all" or device_system(device) == system_filter
    ]

    rows = []

    for device in filtered_devices:
        device_id = html.escape(str(device.get("id", "unknown")))
        os_name = html.escape(str(device.get("os", "Neznámý OS")))
        checked = html.escape(str(device.get("checked", "Neznámý")))
        management_ip = html.escape(str(device.get("management_ip") or "—"))
        count = int(device.get("update_count", 0))
        packages = device.get("packages", [])

        if device.get("error"):
            status = "<span class='status-pill status-error'>Chyba</span>"
        elif count:
            status = f"<span class='status-pill status-updates'>{count} aktualizací</span>"
        else:
            status = "<span class='status-pill status-ok'>Aktuální</span>"

        if packages:
            package_html = "<ul>" + "".join(
                f"<li><code>{html.escape(str(package))}</code></li>"
                for package in packages
            ) + "</ul>"
        else:
            package_html = "<span class='muted'>Žádné dostupné aktualizace</span>"

        rows.append(
            "<tr>"
            f"<td><strong>{device_id}</strong></td>"
            f"<td>{management_ip}</td>"
            f"<td>{os_name}</td>"
            f"<td>{status}</td>"
            f"<td>{checked}</td>"
            f"<td>{package_html}</td>"
            "</tr>"
        )

    update_choices = []
    for device in filtered_devices:
        device_id_raw = str(device.get("id", ""))
        count = int(device.get("update_count", 0))
        is_openwrt = "openwrt" in device.get("groups", [])
        if device.get("can_update"):
            update_choices.append(
                "<label class='update-choice'>"
                f"<input type='checkbox' name='hosts' value='{html.escape(device_id_raw, quote=True)}' "
                f"data-openwrt-firmware='{'true' if is_openwrt else 'false'}' "
                f"{'checked' if count > 0 else ''}> "
                f"<span><strong>{html.escape(device_id_raw)}</strong>"
                f"<small>{'Firmware OpenWrt · aktualizace po jednom' if is_openwrt else f'{count} dostupných aktualizací'}</small></span>"
                "</label>"
            )
        else:
            reason = html.escape(str(device.get("update_reason", "Tento typ není podporován.")))
            update_choices.append(
                "<label class='update-choice disabled'>"
                f"<input type='checkbox' disabled> "
                f"<span><strong>{html.escape(device_id_raw)}</strong>"
                f"<small>{count} aktualizací · {reason}</small></span>"
                "</label>"
            )

    update_modal = "".join(update_choices) or "<p>Pro tento filtr nejsou dostupná žádná zařízení.</p>"

    error_html = (
        f"<div class='error'>{html.escape(error)}</div>" if error else ""
    )
    notice_html = (
        f"<div class='notice'>{html.escape(notice)}</div>" if notice else ""
    )
    proxmox_maintenance_html = render_proxmox_maintenance_card(proxmox_maintenance)

    page = f"""<!doctype html>
<html lang="cs">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Homelab Manager</title>
<style>
:root {{
  color-scheme: light dark;
  --border: #8885;
  --panel: #8881;
  --green: #2e9d58;
  --red: #d64545;
  --blue: #287ac2;
}}
body {{
  font-family: Arial, sans-serif;
  margin: 20px;
  color: var(--primary-text-color, inherit);
  background: var(--primary-background-color, transparent);
}}
h1 {{ margin-bottom: 8px; }}
.back-link {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 8px;
  color: var(--primary-text-color, inherit);
  background: var(--card-background-color, var(--panel));
  text-decoration: none;
  font-weight: 600;
}}
.back-link:hover {{ background: var(--panel); }}
 .summary {{
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin: 20px 0;
}}
.card {{
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--card-background-color, var(--panel));
  min-width: 0;
  box-shadow: 0 2px 8px #0000000a;
}}
.card-label {{ display: block; font-size: .88em; opacity: .75; margin-bottom: 8px; }}
.number {{ display: block; font-size: 1.9em; font-weight: 700; line-height: 1.1; }}
.card-detail {{ display: block; margin-top: 7px; font-size: .8em; opacity: .65; }}
.status-pill {{
  display: inline-block;
  padding: 4px 9px;
  border-radius: 999px;
  font-size: .82em;
  font-weight: 700;
  white-space: nowrap;
}}
.status-updates {{ color: var(--error-color, #d64545); background: #d6454518; }}
.status-ok {{ color: var(--success-color, #2e9d58); background: #2e9d5818; }}
.status-error {{ color: var(--error-color, #d64545); background: #d6454520; }}
.toolbar {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin: 20px 0 10px;
}}
select {{
  color: var(--primary-text-color, inherit);
  background: var(--card-background-color, var(--panel));
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 1em;
}}
table {{ border-collapse: collapse; width: 100%; margin-top: 12px; }}
th, td {{
  padding: 12px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--border);
}}
th {{ background: var(--panel); font-size: .86em; opacity: .8; }}
tbody tr:hover {{ background: var(--panel); }}
@media (max-width: 700px) {{
  body {{ margin: 12px; }}
  .summary {{ grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  .card {{ padding: 12px; }}
  .number {{ font-size: 1.55em; }}
  th, td {{ padding: 9px; }}
}}
button {{
  background: var(--blue);
  color: white;
  border: 0;
  border-radius: 8px;
  padding: 12px 18px;
  font-size: 1em;
  cursor: pointer;
}}
table {{ border-collapse: collapse; width: 100%; margin-top: 18px; }}
th, td {{
  padding: 12px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--border);
}}
th {{ background: var(--panel); }}
.updates {{ color: var(--red); }}
.ok {{ color: var(--green); }}
.error, .notice {{
  padding: 12px;
  margin: 14px 0;
  border-radius: 8px;
}}
.error {{ color: var(--red); border: 1px solid var(--red); }}
.notice {{ border: 1px solid var(--green); }}
code {{ overflow-wrap: anywhere; white-space: normal; }}
dialog {{ width: min(620px, calc(100% - 32px)); max-height: 85vh; overflow: auto; border: 1px solid var(--border); border-radius: 14px; background: var(--card-background-color, var(--primary-background-color, #222)); color: var(--primary-text-color, inherit); padding: 20px; }}
dialog::backdrop {{ background: #0009; }}
.update-choice {{ display: flex; gap: 10px; align-items: flex-start; padding: 10px 0; border-bottom: 1px solid var(--border); }}
.update-choice input {{ margin-top: 4px; }}
.update-choice span {{ display: flex; flex-direction: column; gap: 4px; }}
.update-choice small {{ opacity: .7; }}
.update-choice.disabled {{ opacity: .6; }}
.modal-actions {{ display: flex; gap: 10px; justify-content: flex-end; flex-wrap: wrap; margin-top: 18px; }}
button.secondary {{ background: #777; }}
ul {{ padding-left: 20px; margin: 0; }}
li {{ margin-bottom: 8px; }}
.muted, small {{ opacity: .7; }}
.table-wrap {{ overflow-x: auto; }}
</style>
</head>
<body>
<a class="back-link" href="/config/app/ce59dc59_homelab_manager/info" target="_top" title="Zpět na stránku doplňku Homelab Manager"><span aria-hidden="true">←</span> Zpět na doplněk Homelab Manager</a>
<header>
<h1>Homelab Manager</h1>
<p class="muted">Centrální přehled zařízení a dostupných aktualizací.</p>
</header>
{error_html}
{notice_html}
{proxmox_maintenance_html}
<div class="summary">
  <div class="card">
    <span class="card-label">Spravovaná zařízení</span>
    <span class="number">{len(devices)}</span>
    <span class="card-detail">Celkem v inventáři</span>
  </div>
  <div class="card">
    <span class="card-label">Dostupné aktualizace</span>
    <span class="number">{total_updates}</span>
    <span class="card-detail">Napříč všemi systémy</span>
  </div>
  <div class="card">
    <span class="card-label">Vyžadují pozornost</span>
    <span class="number">{devices_with_updates}</span>
    <span class="card-detail">Zařízení s aktualizacemi</span>
  </div>
  <div class="card">
    <span class="card-label">Chyby kontroly</span>
    <span class="number">{device_errors}</span>
    <span class="card-detail">Zařízení s chybou načtení</span>
  </div>
</div>
<div class="toolbar">
  <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
    <a class="back-link" href="terminal-test" title="Bezpečná simulace živého terminálu">Otestovat živý terminál</a>
    <label for="system">Zobrazit systém: </label>
    <form method="get" action="" style="display:inline-block; margin-left: 6px;">
  <select id="system" name="system" onchange="this.form.submit()">
    <option value="all" {"selected" if system_filter == "all" else ""}>Všechna zařízení</option>
    <option value="debian" {"selected" if system_filter == "debian" else ""}>Debian</option>
    <option value="proxmox" {"selected" if system_filter == "proxmox" else ""}>Proxmox VE</option>
    <option value="openwrt" {"selected" if system_filter == "openwrt" else ""}>OpenWrt</option>
    <option value="homeassistant" {"selected" if system_filter == "homeassistant" else ""}>Home Assistant</option>
  </select>
</form>
  </div>
  <div style="display:flex; gap:8px; flex-wrap:wrap;">
    <form method="post" action="">
      <button type="submit">Zkontrolovat aktualizace</button>
    </form>
    <button type="button" onclick="document.getElementById('update-dialog').showModal()">Aktualizovat vybraná zařízení</button>
  </div>
</div>
<dialog id="update-dialog">
  <h2>Aktualizovat zařízení</h2>
  <p>Výběr vychází z aktuálního filtru dashboardu. Zařízení s vypnutou aktualizační politikou nebo nepodporovaným systémem nelze vybrat.</p>
  <form method="post" action="install?system={html.escape(system_filter, quote=True)}" onsubmit="return confirmUpdateSelection()">
    <div class="update-list">{update_modal}</div>
    <p id="selected-summary" class="muted"></p>
    <div class="modal-actions">
      <button type="button" class="secondary" onclick="document.getElementById('update-dialog').close()">Zrušit</button>
      <button type="submit">Potvrdit instalaci</button>
    </div>
  </form>
</dialog>
<script>
function confirmProxmoxMaintenanceStart() {{
  return confirm('Spustit přípravu údržby Proxmoxu? Nejdříve proběhne kontrola, poté záloha LXC 103 a VM 104 a následně instalace balíčků. Hostitel se automaticky nerestartuje.');
}}
function confirmUpdateSelection() {{
  const selected = Array.from(document.querySelectorAll('#update-dialog input[name="hosts"]:checked'));
  if (!selected.length) {{
    alert('Vyber alespoň jedno podporované zařízení.');
    return false;
  }}
  const names = selected.map(el => el.value);
  const hasOpenWrt = selected.some(el => el.dataset.openwrtFirmware === 'true');
  const message = hasOpenWrt
    ? 'OpenWrt firmware se aktualizuje po jednom. Routery, které mají dostupné aktualizace, se restartují a po každém upgradu se ověří SSH, model, ZeroTier a zbývající aktualizace. Při chybě se další routery nespustí.'
    : 'Debian balíčky se aktualizují bez plánovaného restartu.';
  return confirm('Opravdu pokračovat pro ' + names.length + ' zařízení?\\n\\n' + names.join(', ') + '\\n\\n' + message);
}}
function refreshSelectedSummary() {{
  const selected = document.querySelectorAll('#update-dialog input[name="hosts"]:checked').length;
  const summary = document.getElementById('selected-summary');
  if (summary) summary.textContent = 'Vybraná zařízení: ' + selected;
}}
document.querySelectorAll('#update-dialog input[name="hosts"]').forEach(el => el.addEventListener('change', refreshSelectedSummary));
refreshSelectedSummary();
</script>
<p class="muted">Zobrazeno {len(filtered_devices)} z {len(devices)} zařízení. Souhrnné statistiky výše zahrnují všechna zařízení.</p>
<div class="table-wrap">
<table>
<thead>
<tr>
  <th>Zařízení</th>
  <th>Management IP</th>
  <th>Operační systém</th>
  <th>Aktualizace</th>
  <th>Poslední kontrola</th>
  <th>Dostupné balíčky</th>
</tr>
</thead>
<tbody>
{''.join(rows) or '<tr><td colspan="6">Zatím nejsou k dispozici žádné výsledky.</td></tr>'}
</tbody>
</table>
</div>
<p><small>Kontrola pouze zjišťuje dostupné aktualizace. Balíčky neinstaluje a zařízení nerestartuje.</small></p>
</body>
</html>"""

    return page


def render_install_page(job_id, hosts, system_filter="all", simulation=False):
    job_id_json = json.dumps(job_id)
    host_list = "".join(f"<li><code>{html.escape(str(host))}</code></li>" for host in hosts)
    safe_filter = html.escape(system_filter, quote=True)
    page = """<!doctype html>
<html lang="cs"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Aktualizace zařízení · Homelab Manager</title>
<style>
:root { color-scheme: light dark; --border:#8885; --panel:#8881; --blue:#287ac2; --green:#2e9d58; --red:#d64545; }
body { font-family:Arial,sans-serif; margin:20px; color:var(--primary-text-color,inherit); background:var(--primary-background-color,transparent); }
main { max-width:1100px; margin:0 auto; } header,.toolbar { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
.card { border:1px solid var(--border); border-radius:12px; padding:16px; background:var(--card-background-color,var(--panel)); margin:16px 0; }
#job-status { font-weight:700; } #job-status.running,#job-status.queued { color:var(--blue); } #job-status.completed { color:var(--green); } #job-status.failed { color:var(--red); }
#terminal { background:#101820; color:#d1d5db; border-radius:10px; padding:16px; min-height:300px; max-height:65vh; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; font:13px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace; }
button,.button { display:inline-block; background:var(--blue); color:white; border:0; border-radius:8px; padding:11px 16px; font-size:1em; text-decoration:none; cursor:pointer; } .muted { opacity:.7; }
</style></head><body><main>
<header><div><h1>Průběh aktualizace</h1><p class="muted" id="terminal-description">__TERMINAL_DESCRIPTION__</p></div><span id="job-status" class="queued">Čekám na spuštění…</span></header>
<section class="card"><strong>Vybraná zařízení</strong><ul>__HOST_LIST__</ul><p id="job-message" class="muted">Připojuji se k úloze…</p></section>
<pre id="terminal" aria-live="polite">Čekám na první výstup Ansible…</pre>
<div class="toolbar"><p class="muted">Log se obnovuje automaticky každou sekundu.</p><a class="button" href="./?system=__SYSTEM_FILTER__">Zpět na přehled zařízení</a></div>
</main><script>
const jobId = __JOB_ID_JSON__;
const statusEl = document.getElementById('job-status'); const messageEl = document.getElementById('job-message'); const terminalEl = document.getElementById('terminal');
const labels = { queued:'Ve frontě', running:'Probíhá', completed:'Dokončeno', failed:'Selhalo' };
async function pollInstallJob() {
  try {
    const response = await fetch('install-status?job_id=' + encodeURIComponent(jobId), {cache:'no-store'});
    const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Stav úlohy není dostupný.');
    const wasNearBottom = terminalEl.scrollTop + terminalEl.clientHeight >= terminalEl.scrollHeight - 40;
    terminalEl.textContent = data.output || 'Čekám na první výstup Ansible…'; if (wasNearBottom) terminalEl.scrollTop = terminalEl.scrollHeight;
    statusEl.textContent = labels[data.status] || data.status || 'Neznámý stav'; statusEl.className = data.status || ''; messageEl.textContent = data.message || '';
    if (data.firmware_update) {
      document.getElementById('terminal-description').textContent = 'OpenWrt firmware: routery se aktualizují postupně. Po každém restartu se ověří dostupnost a stav; při chybě se fronta zastaví.';
    }
    if (data.status === 'queued' || data.status === 'running') window.setTimeout(pollInstallJob, 1000);
    else if (data.returncode === 0 && !data.simulation && !data.firmware_update) messageEl.textContent += ' Zařízení se automaticky nerestartovala.';
  } catch (error) { messageEl.textContent = 'Nepodařilo se načíst průběh; zkouším znovu. ' + error.message; window.setTimeout(pollInstallJob, 3000); }
}
pollInstallJob();
</script></body></html>"""
    return page.replace("__JOB_ID_JSON__", job_id_json).replace("__HOST_LIST__", host_list).replace("__SYSTEM_FILTER__", safe_filter).replace("__TERMINAL_DESCRIPTION__", "Simulovaný výstup – bez Ansible a bez připojení ke vzdáleným zařízením." if simulation else "Živý výstup Ansible a vzdálených zařízení.")


def render_terminal_test_page(error=None):
    error_html = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    return f"""<!doctype html>
<html lang="cs"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Test živého terminálu · Homelab Manager</title>
<style>
:root {{ color-scheme:light dark; --border:#8885; --panel:#8881; --blue:#287ac2; --red:#d64545; }}
body {{ font-family:Arial,sans-serif; margin:20px; color:var(--primary-text-color,inherit); background:var(--primary-background-color,transparent); }}
main {{ max-width:760px; margin:0 auto; }} section {{ border:1px solid var(--border); border-radius:12px; padding:20px; background:var(--card-background-color,var(--panel)); }}
button,.button {{ display:inline-block; background:var(--blue); color:white; border:0; border-radius:8px; padding:11px 16px; font-size:1em; text-decoration:none; cursor:pointer; }}
.error {{ color:var(--red); }} .muted {{ opacity:.7; }}
</style></head><body><main><section>
<h1>Test živého terminálu</h1>
<p>Tato kontrola vytvoří pouze simulovanou úlohu. Nespustí Ansible, nepřipojí se k žádnému zařízení a nezmění žádné balíčky.</p>
{error_html}
<form method="post" action="">
<button type="submit">Spustit bezpečnou simulaci</button>
<a class="button" href="./">Zpět na přehled</a>
</form>
<p class="muted">Simulace trvá přibližně 10 sekund.</p>
</section></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, page, status=200):
        body = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(self.path)
        request_path = parsed.path.rstrip("/") or "/"
        # Home Assistant may keep its app/Ingress prefix in the forwarded URL.
        # Match application routes by their final path component.
        if request_path == "/proxmox-maintenance-status" or request_path.endswith("/proxmox-maintenance-status"):
            job_id = parse_qs(parsed.query).get("job_id", [""])[0]
            try:
                self.send_html(render_proxmox_maintenance_page(job_id))
            except ValueError as exc:
                self.send_html(render_proxmox_maintenance_page("0" * 32, str(exc)), status=400)
            return

        if request_path == "/proxmox-maintenance-job" or request_path.endswith("/proxmox-maintenance-job"):
            job_id = parse_qs(parsed.query).get("job_id", [""])[0]
            if not re.fullmatch(r"[0-9a-f]{32}", job_id):
                self.send_json({"error": "Neplatné ID úlohy Proxmoxu."}, status=400)
                return
            try:
                data = api_request(f"/api/proxmox/maintenance/jobs/{job_id}", timeout=15)
                self.send_json(data)
            except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
                logger.warning("Could not load Proxmox maintenance job %s: %s", job_id, type(exc).__name__)
                status = exc.code if isinstance(exc, HTTPError) else 502
                detail = "Stav údržby Proxmoxu není právě dostupný."
                if isinstance(exc, HTTPError):
                    try:
                        payload = json.loads(exc.read().decode("utf-8"))
                        detail = str(payload.get("detail") or detail)
                    except (ValueError, OSError):
                        pass
                self.send_json({"error": detail}, status=status)
            return

        if request_path == "/terminal-test" or request_path.endswith("/terminal-test"):
            self.send_html(render_terminal_test_page())
            return

        if request_path == "/install-status" or request_path.endswith("/install-status"):
            job_id = parse_qs(parsed.query).get("job_id", [""])[0]
            if not re.fullmatch(r"[0-9a-f]{32}", job_id):
                self.send_json({"error": "Neplatné ID úlohy."}, status=400)
                return
            try:
                data = api_request(f"/api/updates/install/jobs/{job_id}", timeout=15)
                self.send_json(data)
            except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
                logger.warning("Could not load update job %s: %s", job_id, type(exc).__name__)
                status = exc.code if isinstance(exc, HTTPError) else 502
                self.send_json({"error": "Stav aktualizace se nepodařilo načíst."}, status=status)
            return

        if parsed.path not in ("/", "/index.html"):
            self.send_error(404)
            return

        system_filter = parse_qs(parsed.query).get("system", ["all"])[0]
        allowed_filters = {"all", "debian", "proxmox", "openwrt", "homeassistant"}
        if system_filter not in allowed_filters:
            system_filter = "all"

        try:
            compatibility_notice = None
            try:
                data = api_request("/api/update-targets", timeout=15)
            except HTTPError as api_exc:
                # Older controller API versions expose /api/updates but not
                # /api/update-targets. Keep the dashboard useful while the
                # controller service is being updated.
                if api_exc.code != 404:
                    raise
                data = api_request("/api/updates", timeout=15)
                compatibility_notice = (
                    "API řadiče zatím nepodporuje /api/update-targets. "
                    "Zobrazuji dostupné výsledky z /api/updates; "
                    "pro správu vybraných aktualizací aktualizuj API na řadiči."
                )
            devices = data.get("devices", [])
            devices.extend(supervisor_devices())
            proxmox_maintenance = None
            try:
                proxmox_maintenance = api_request("/api/proxmox/maintenance", timeout=15)
            except HTTPError as maintenance_exc:
                if maintenance_exc.code != 404:
                    logger.warning("Could not load Proxmox maintenance status: HTTP %s", maintenance_exc.code)
            except (URLError, TimeoutError, ValueError, OSError) as maintenance_exc:
                logger.warning("Could not load Proxmox maintenance status: %s", type(maintenance_exc).__name__)
            page = render_page(
                devices,
                error=compatibility_notice,
                system_filter=system_filter,
                proxmox_maintenance=proxmox_maintenance,
            )
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            logger.warning("Could not load updates: %s", type(exc).__name__)
            page = render_page(
                [],
                error="Nepodařilo se načíst data z API. Zkontroluj API a konfiguraci doplňku.",
            )

        self.send_html(page)

    def do_POST(self):
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(self.path)
        request_path = parsed.path.rstrip("/") or "/"
        if request_path == "/proxmox-maintenance/start" or request_path.endswith("/proxmox-maintenance/start"):
            try:
                result = api_request(
                    "/api/proxmox/maintenance/start",
                    method="POST",
                    timeout=30,
                )
                job_id = result.get("job_id")
                if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
                    raise ValueError("API nevrátilo platné ID úlohy Proxmoxu.")
                self.send_html(render_proxmox_maintenance_page(job_id))
            except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
                logger.exception("Could not start Proxmox maintenance")
                message = "Údržbu Proxmoxu se nepodařilo spustit."
                if isinstance(exc, HTTPError):
                    try:
                        detail = json.loads(exc.read().decode("utf-8")).get("detail")
                        if detail:
                            message = str(detail)
                    except (ValueError, OSError):
                        pass
                self.send_html(render_proxmox_maintenance_page("0" * 32, message), status=502)
            return

        if request_path == "/proxmox-maintenance/reboot" or request_path.endswith("/proxmox-maintenance/reboot"):
            job_id = ""
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 2048:
                    raise ValueError("Chybí ID úlohy.")
                form = parse_qs(self.rfile.read(length).decode("utf-8"))
                job_id = form.get("job_id", [""])[0]
                if not re.fullmatch(r"[0-9a-f]{32}", job_id):
                    raise ValueError("Neplatné ID úlohy Proxmoxu.")
                api_request(
                    f"/api/proxmox/maintenance/jobs/{job_id}/reboot",
                    method="POST",
                    timeout=15,
                    payload={"confirm": True},
                )
                self.send_html(render_proxmox_maintenance_page(job_id))
            except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
                logger.exception("Could not approve Proxmox reboot")
                message = "Schválení restartu Proxmoxu se nepodařilo."
                if isinstance(exc, HTTPError):
                    try:
                        detail = json.loads(exc.read().decode("utf-8")).get("detail")
                        if detail:
                            message = str(detail)
                    except (ValueError, OSError):
                        pass
                fallback_id = job_id if re.fullmatch(r"[0-9a-f]{32}", job_id) else "0" * 32
                self.send_html(render_proxmox_maintenance_page(fallback_id, message), status=502)
            return

        if request_path == "/terminal-test" or request_path.endswith("/terminal-test"):
            try:
                result = api_request(
                    "/api/updates/install/simulate",
                    method="POST",
                    timeout=15,
                )
                job_id = result.get("job_id")
                if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
                    raise ValueError("API nevrátilo platné ID simulované úlohy.")
                hosts = result.get("hosts", ["SIMULACE – bez připojení k zařízení"])
                self.send_html(render_install_page(job_id, hosts, "all", simulation=True))
            except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
                logger.exception("Could not start terminal simulation")
                message = "Simulaci se nepodařilo spustit. Ověř API a logy doplňku."
                if isinstance(exc, HTTPError):
                    try:
                        detail = json.loads(exc.read().decode("utf-8")).get("detail")
                        if detail:
                            message = str(detail)
                    except (ValueError, OSError):
                        pass
                self.send_html(render_terminal_test_page(message))
            return

        if request_path == "/install" or request_path.endswith("/install"):
            system_filter = parse_qs(parsed.query).get("system", ["all"])[0]
            allowed_filters = {"all", "debian", "proxmox", "openwrt", "homeassistant"}
            if system_filter not in allowed_filters:
                system_filter = "all"
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 20000:
                    raise ValueError("Invalid form size")
                form_body = self.rfile.read(length).decode("utf-8") if length else ""
                form = parse_qs(form_body)
                hosts = form.get("hosts", [])
                if not hosts:
                    data = api_request("/api/update-targets", timeout=15)
                    devices = data.get("devices", [])
                    devices.extend(supervisor_devices())
                    page = render_page(
                        devices,
                        notice="Nebyla vybrána žádná zařízení. Vyber alespoň jedno podporované zařízení.",
                        system_filter=system_filter,
                    )
                    self.send_html(page)
                    return
                result = api_request(
                    "/api/updates/install/start",
                    method="POST",
                    timeout=15,
                    payload={"hosts": hosts},
                )
                job_id = result.get("job_id")
                if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
                    raise ValueError("API nevrátilo platné ID úlohy aktualizace.")
                self.send_html(render_install_page(job_id, hosts, system_filter))
                return
            except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
                logger.exception("Selected package update failed")
                message = "Aktualizaci se nepodařilo dokončit. Ověř povolení zařízení a logy API."
                if isinstance(exc, HTTPError):
                    try:
                        detail = json.loads(exc.read().decode("utf-8")).get("detail")
                        if detail:
                            message = str(detail)
                    except (ValueError, OSError):
                        pass
                try:
                    data = api_request("/api/update-targets", timeout=15)
                    devices = data.get("devices", [])
                    devices.extend(supervisor_devices())
                except (HTTPError, URLError, TimeoutError, ValueError, OSError):
                    devices = []
                page = render_page(devices, error=message, system_filter=system_filter)
            self.send_html(page)
            return

        if parsed.path not in ("/", "/check"):
            self.send_error(404)
            return
        system_filter = parse_qs(parsed.query).get("system", ["all"])[0]
        allowed_filters = {"all", "debian", "proxmox", "openwrt", "homeassistant"}
        if system_filter not in allowed_filters:
            system_filter = "all"

        try:
            data = api_request(
                "/api/updates/check",
                method="POST",
                timeout=330,
            )
            target_data = api_request("/api/update-targets", timeout=15)
            devices = target_data.get("devices", [])
            devices.extend(supervisor_devices())
            total_updates = sum(int(device.get("update_count", 0)) for device in devices)
            notice = (
                "Kontrola dokončena. "
                f"Zobrazené položky: {len(devices)}, "
                f"dostupné aktualizace: {total_updates}."
            )
            page = render_page(devices, notice=notice, system_filter=system_filter)
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            logger.warning("Update check failed: %s", type(exc).__name__)
            try:
                data = api_request("/api/update-targets", timeout=15)
                devices = data.get("devices", [])
                devices.extend(supervisor_devices())
            except (HTTPError, URLError, TimeoutError, ValueError, OSError):
                devices = []

            page = render_page(
                devices,
                error="Kontrola aktualizací selhala. Zkontroluj logy API a doplňku.",
                system_filter=system_filter,
            )

        self.send_html(page)

    def log_message(self, fmt, *args):
        logger.info("%s", fmt % args)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s:%(name)s:%(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    server = ThreadingHTTPServer(("0.0.0.0", 8099), Handler)
    logger.info("Homelab Manager add-on listening on port 8099")
    server.serve_forever()
