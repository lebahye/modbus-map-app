const state = {
  settings: { site_name: "", prepared_by: "", has_logo: false },
  simulator: null,
  devices: [],
  templates: [],
  profiles: [],
  rows: [],
  mapDevice: null,
  summary: null,
  points: [],
  profile: null,
  selected: new Map(),
  job: null,
  filter: "",
  deviceFilter: "",
  selectedOnly: false,
  serialPorts: [],
  testResult: null,
  directForm: {
    kind: "rs232",
    serial_port: "",
    baud: 9600,
    parity: "N",
    stopbits: 1,
    bytesize: 8,
    framing: "rtu",
    rts_mode: "off",
    echo_suppress: false,
    unit_id: 1,
    host: "",
    remembered: "",
  },
  seenSerialPorts: null,
  freshPorts: [],
  directInfo: null,
  portWatch: null,
  discoverForm: {
    kind: "tcp",
    framing: "rtu",
    hosts: "",
    port: 502,
    gateway_port: 4001,
    serial_port: "",
    baud: 9600,
    parity: "N",
    stopbits: 1,
    bytesize: 8,
    rts_mode: "off",
    echo_suppress: false,
    unit_start: 1,
    unit_end: 32,
    timeout: 0.8,
    retries: 0,
    delay_ms: 100,
    stop_after_timeouts: 6,
    then_scan: false,
    test_unit: 1,
    test_address: 0,
  },
  scanForm: {
    coil: true, coilStart: 0, coilCount: 32,
    discrete: true, discreteStart: 0, discreteCount: 32,
    input: true, inputStart: 0, inputCount: 32,
    holding: true, holdingStart: 0, holdingCount: 48,
    chunk: 32, timeout: 0.8, retries: 0, delay_ms: 25,
  },
  reportForm: { title: "", notes: "", read_first: true, profileId: "" },
};

const TITLES = {
  overview: ["Survey", "Modbus MAP"],
  discover: ["Connections", "Find devices"],
  direct: ["On the device", "Direct connect"],
  devices: ["Survey", "Devices"],
  map: ["Register map", "What responded"],
  templates: ["Library", "Register templates"],
  template: ["Library", "Edit template"],
  points: ["Selection", "Points for the report"],
  report: ["Export", "PDF report"],
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function detailOf(body) {
  const detail = body && (body.detail || body.error);
  if (Array.isArray(detail)) return detail.map((item) => item.msg || JSON.stringify(item)).join("; ");
  return detail || "Request failed";
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  if (!response.ok) {
    if (type.includes("json")) throw new Error(detailOf(await response.json()));
    throw new Error((await response.text()) || response.statusText);
  }
  if (type.includes("json")) return response.json();
  return response;
}

function toast(message) {
  const el = document.getElementById("toast");
  el.hidden = false;
  el.textContent = message;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { el.hidden = true; }, 4200);
}

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

function route() {
  const raw = (location.hash || "#overview").slice(1);
  const [name, id] = raw.split("/");
  const known = ["overview", "discover", "direct", "devices", "map", "templates", "template", "points", "report"];
  if (!known.includes(name)) return { name: "overview", id: null };
  return { name, id: id ? Number(id) : null };
}

function go(hash) { location.hash = hash; }

function suggestedName(row) {
  if (row.name && String(row.name).trim()) return String(row.name).trim();
  const label = { coil: "Coil", discrete: "Discrete", input: "Input", holding: "Holding" }[row.function] || "Point";
  if (row.bit !== null && row.bit !== undefined && row.bit !== "") return `${label} ${row.address}.${row.bit}`;
  return `${label} ${row.address}`;
}

function selectionKey(deviceId, row) {
  const bit = row.bit === null || row.bit === undefined || row.bit === "" ? "" : row.bit;
  return `${deviceId}|${row.function}|${row.address}|${bit}`;
}

function payloadFrom(row, deviceId) {
  return {
    device_id: Number(deviceId || row.device_id),
    name: suggestedName(row),
    function: row.function,
    address: Number(row.address),
    data_type: row.data_type,
    word_order: row.word_order || "ABCD",
    scale: row.scale === "" || row.scale === undefined || row.scale === null ? 1 : Number(row.scale),
    offset: row.offset === "" || row.offset === undefined || row.offset === null ? 0 : Number(row.offset),
    units: row.units || "",
    bit: row.data_type === "bit" ? Number(row.bit) : null,
    description: row.description || "",
  };
}

function pill(text) {
  const value = text || "idle";
  const kind = value === "good" || value === "scanned" || value === "matched" ? "good"
    : value === "error" || value === "timeout" || value === "exception" || value === "decode error" ? "bad"
    : value === "no response" || value === "unsupported" || value === "not read" || value === "scanning" ? "warn"
    : "";
  return `<span class="pill ${kind}">${esc(value)}</span>`;
}

function bindValue(path) {
  const [group, key] = path.split(".");
  return esc(state[group][key]);
}

async function refreshSim() {
  state.simulator = await api("/api/simulator");
  const el = document.getElementById("sim-pill");
  const sim = state.simulator;
  el.innerHTML = `<span class="dot ${sim.running ? "on" : ""}"></span> Simulator ${sim.running ? ":" + sim.port : "off"}`;
}

function paintJob() {
  const log = document.getElementById("job-log");
  const status = document.getElementById("job-status");
  if (!state.job) return;
  if (log) {
    log.textContent = (state.job.logs || []).join("\n") || "Waiting…";
    log.scrollTop = log.scrollHeight;
  }
  if (status) status.innerHTML = `${pill(state.job.status)} <span class="muted">${esc(state.job.message || "")}</span>`;
}

async function watchJob(id) {
  const started = Date.now();
  while (Date.now() - started < 10 * 60 * 1000) {
    const job = await api("/api/jobs/" + id);
    state.job = job;
    paintJob();
    if (job.status !== "running") return job;
    await sleep(350);
  }
  throw new Error("Still running. Check the device list in a moment.");
}

function setHeading(name) {
  const [eyebrow, title] = TITLES[name] || TITLES.overview;
  document.getElementById("eyebrow").textContent = eyebrow;
  document.getElementById("title").textContent = title;
  document.querySelectorAll("[data-nav]").forEach((button) => {
    const nav = button.dataset.nav;
    const active = nav === name || (name === "template" && nav === "templates") || (name === "map" && nav === "map");
    button.classList.toggle("active", active);
  });
}

async function render() {
  if (state.portWatch) {
    clearInterval(state.portWatch);
    state.portWatch = null;
  }
  const token = ++render.token;
  const { name, id } = route();
  setHeading(name);
  document.getElementById("top-actions").innerHTML = "";
  try {
    await refreshSim();
    if (token !== render.token) return;
    scheduleUpdateCheck();
    if (name === "overview") await paintOverview();
    else if (name === "discover") await paintDiscover();
    else if (name === "direct") await paintDirect();
    else if (name === "devices") await paintDevices();
    else if (name === "map") await paintMap(id);
    else if (name === "templates" || name === "template") await paintTemplates(name === "template" ? id : null);
    else if (name === "points") await paintPoints();
    else if (name === "report") await paintReport(id);
    paintJob();
  } catch (error) {
    if (token === render.token) toast(error.message || String(error));
  }
}
render.token = 0;

async function paintOverview() {
  const token = render.token;
  state.settings = await api("/api/settings");
  if (token !== render.token) return;
  const sim = state.simulator;
  const devices = (sim.devices || []).map((device) => `
    <tr>
      <td class="mono">${device.unit_id}</td>
      <td>${esc(device.label)}</td>
      <td>${esc(device.vendor || "—")}</td>
      <td class="mono">${esc(device.product_code || "no ID")}</td>
    </tr>`).join("");
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <div class="note">
        <strong>Devices do not publish their register map.</strong>
        Modbus MAP discovers who is on the wire, reads the identification block when a device has one (function 43/14), and probes which addresses answer. Names, units, and scaling come from a template you import from the vendor manual — or from labels you type and save.
      </div>
      <div class="grid steps">
        ${step(1, "Discover", "A network sweep, or Direct connect for one device on a cable.", "direct")}
        ${step(2, "Scan", "Chunked reads. A rejected block is split. A timeout is not.", "devices")}
        ${step(3, "Label", "Auto-match a template from the device ID, or assign one.", "templates")}
        ${step(4, "Select", "Check the points the report should carry. Read them live.", "points")}
        ${step(5, "Report", "PDF with a title page, device summary, and point tables.", "report")}
      </div>
      <div class="grid two">
        <section class="card">
          <h2>Site</h2>
          <p class="muted">Printed on the title page. Stored in ${esc(state.settings.data_dir || "your user folder")}, not in the app folder, so an update keeps it.</p>
          <div class="fields" style="margin-top:12px">
            <div class="field wide"><label>Site name</label><input data-bind="settings.site_name" value="${esc(state.settings.site_name)}" placeholder="Harbor Tower" /></div>
            <div class="field wide"><label>Prepared by</label><input data-bind="settings.prepared_by" value="${esc(state.settings.prepared_by)}" placeholder="Facilities engineering" /></div>
          </div>
          <div style="margin-top:12px"><button class="btn primary" data-action="save-settings" type="button">Save site</button></div>
        </section>
        <section class="card">
          <h2>Built-in simulator</h2>
          <p class="muted">${sim.running ? `Listening on ${esc(sim.host)}:${sim.port}.` : "Stopped."} Six BMS-style units: an air handler, a chiller, a meter, two VAV boxes, and a dumb IO module with no identification.</p>
          <div class="row-actions" style="margin:12px 0">
            <button class="btn" type="button" data-action="sim-start">Start</button>
            <button class="btn" type="button" data-action="sim-stop">Stop</button>
            <button class="btn primary" type="button" data-action="demo-scan">Scan the simulator</button>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Unit</th><th>Name</th><th>Vendor</th><th>Product</th></tr></thead>
              <tbody>${devices}</tbody>
            </table>
          </div>
        </section>
      </div>
      <section class="card">
        <h2>Updates</h2>
        <p class="muted">The sidebar shows the running version. Checking only looks. Update now is refused while a discovery or scan is running, and it never replaces the app in the middle of one. A git checkout uses the login already on this computer. A packaged .exe or .app checks the latest public GitHub Release and shows a download link. It does not replace itself. A version-manifest URL, if you set one, is used instead. A token for that URL stays in this user folder and is not shown again.</p>
        <label class="checkline" style="display:flex;gap:8px;align-items:center;margin:12px 0">
          <input id="check-on-startup" type="checkbox" ${state.settings.check_updates_on_startup !== false ? "checked" : ""} />
          Check for updates when the app opens
        </label>
        <div class="field wide"><label>Version manifest URL</label><input id="manifest-url" value="${esc(state.settings.update_manifest_url || "")}" placeholder="Leave empty to use GitHub Releases" /></div>
        <div class="field wide" style="margin-top:8px"><label>Manifest token</label><input id="manifest-token" type="password" autocomplete="off" placeholder="${state.settings.has_update_token ? "Saved. Leave blank to keep it." : "Optional bearer token"}" /></div>
        ${state.settings.has_update_token ? `<label class="checkline" style="display:flex;gap:8px;align-items:center;margin-top:8px"><input id="clear-token" type="checkbox" /> Remove the saved token</label>` : ""}
        <div style="margin-top:12px"><button class="btn" data-action="save-update-settings" type="button">Save update settings</button></div>
      </section>
      <div class="caution">
        <strong>On a live building network, stay slow.</strong>
        Default delay is 100 ms between discovery probes, timeouts are not split into single-address retries, and an unsupported function code is not binary-searched. The UI binds to this PC. Do not publish it on the building LAN.
      </div>
    </div>`;
}

function step(n, title, text, hash) {
  return `<button class="step" type="button" data-nav="${hash}"><div class="n">0${n}</div><strong>${title}</strong><span class="muted">${text}</span></button>`;
}

const CONNECTION_KINDS = [
  ["tcp", "Modbus TCP", "Ethernet. MBAP framing on port 502."],
  ["rtu_tcp", "RTU over TCP", "Raw RTU on a TCP socket. For an Ethernet-to-serial gateway."],
  ["rs232", "RS-232", "Serial, point to point. RTU or ASCII."],
  ["rs485_2", "RS-485 2-wire", "Half duplex. One twisted pair. RTS toggles direction."],
  ["rs485_4", "RS-485 4-wire", "Full duplex. Separate transmit and receive pairs."],
];

function serialKind(kind) {
  return kind === "rs232" || kind === "rs485_2" || kind === "rs485_4";
}

function frameGapMs(form) {
  const baud = Number(form.baud) || 9600;
  if (baud > 19200) return "1.75";
  const bits = 1 + Number(form.bytesize) + (form.parity === "N" ? 0 : 1) + Number(form.stopbits);
  return ((3.5 * bits / baud) * 1000).toFixed(2);
}

async function paintDiscover() {
  const token = render.token;
  try {
    state.serialPorts = (await api("/api/serial-ports")).ports || [];
  } catch {
    state.serialPorts = [];
  }
  if (token !== render.token) return;
  const form = state.discoverForm;
  const kind = form.kind;
  const serial = serialKind(kind);
  const portOptions = state.serialPorts.map((port) => {
    const label = port.description && port.description !== port.device
      ? `${port.device} — ${port.description}`
      : port.device;
    return `<option value="${esc(port.device)}" ${form.serial_port === port.device ? "selected" : ""}>${esc(label)}</option>`;
  }).join("");
  const test = state.testResult
    ? `<div class="${state.testResult.ok ? "note" : "caution"}" style="margin-top:12px"><strong>${esc(state.testResult.title)}</strong>${esc(state.testResult.message)}${state.testResult.hint ? `<div style="margin-top:6px">${esc(state.testResult.hint)}</div>` : ""}</div>`
    : "";
  document.getElementById("top-actions").innerHTML = `
    <button class="btn primary" type="button" data-action="demo-scan">Scan the simulator</button>`;
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <section class="card">
        <h2>Connection</h2>
        <p class="muted">Pick how this PC reaches the devices. Every option is read-only, and discovery waits between requests.</p>
        <div class="kinds" style="margin-top:12px">
          ${CONNECTION_KINDS.map(([id, title, text]) => `
            <button type="button" class="${kind === id ? "active" : ""}" data-action="set-kind" data-kind="${id}">
              <strong>${title}</strong><span>${text}</span>
            </button>`).join("")}
        </div>
      </section>
      <section class="card">
        <h2>${esc(CONNECTION_KINDS.find((item) => item[0] === kind)[1])}</h2>
        ${kind === "tcp" ? `<p class="muted">One host, a dash range, a comma list, or a small CIDR. A gateway is one IP with many unit IDs — set “stop after timeouts” to 0 so a gap does not end the sweep.</p>` : ""}
        ${kind === "rtu_tcp" ? `<p class="muted">The gateway forwards raw Modbus RTU frames. This is not Modbus TCP, so do not point it at port 502 unless that gateway really speaks RTU there. A common gateway port is 4001 or 5020.</p>` : ""}
        ${serial ? `<p class="muted">Ports are the ones this computer can see right now. On macOS, open a <span class="mono">/dev/cu.*</span> port, not <span class="mono">/dev/tty.*</span>. ASCII is often 7 data bits, even parity, 1 stop bit. RTU is almost always 8N1.</p>` : ""}
        <div class="fields" style="margin-top:12px">
          ${serial ? "" : `
            <div class="field wide"><label>Hosts</label><input data-bind="discoverForm.hosts" value="${esc(form.hosts)}" placeholder="${kind === "tcp" ? "10.20.1.10-10.20.1.40" : "10.20.1.50"}" /></div>
            <div class="field"><label>${kind === "tcp" ? "Modbus TCP port" : "Gateway TCP port"}</label><input type="number" data-bind="discoverForm.${kind === "tcp" ? "port" : "gateway_port"}" value="${esc(kind === "tcp" ? form.port : form.gateway_port)}" /></div>
          `}
          ${serial ? `
            <div class="field wide"><label>Serial port</label>
              <select id="serial-port-select" data-bind="discoverForm.serial_port">
                <option value="">Choose a port</option>
                ${portOptions}
                ${form.serial_port && !state.serialPorts.some((port) => port.device === form.serial_port) ? `<option value="${esc(form.serial_port)}" selected>${esc(form.serial_port)}</option>` : ""}
              </select>
            </div>
            <div class="field"><label>Or type a name</label><input data-bind="discoverForm.serial_port" value="${esc(form.serial_port)}" placeholder="COM3 or /dev/cu.usbserial-1" /></div>
            <div class="field"><label>Baud</label>
              <select data-bind="discoverForm.baud">${[1200,2400,4800,9600,19200,38400,57600,115200].map((b) => `<option value="${b}" ${Number(form.baud)===b?"selected":""}>${b}</option>`).join("")}</select>
            </div>
            <div class="field"><label>Data bits</label>
              <select data-bind="discoverForm.bytesize">${[8,7].map((b) => `<option value="${b}" ${Number(form.bytesize)===b?"selected":""}>${b}</option>`).join("")}</select>
            </div>
            <div class="field"><label>Parity</label>
              <select data-bind="discoverForm.parity">${["N","E","O"].map((p) => `<option value="${p}" ${form.parity===p?"selected":""}>${p}</option>`).join("")}</select>
            </div>
            <div class="field"><label>Stop bits</label>
              <select data-bind="discoverForm.stopbits">${[1, 1.5, 2].map((p) => `<option value="${p}" ${Number(form.stopbits)===p?"selected":""}>${p}</option>`).join("")}</select>
            </div>
            <div class="field"><label>Framing</label>
              <select data-bind="discoverForm.framing">
                <option value="rtu" ${form.framing==="rtu"?"selected":""}>Modbus RTU</option>
                <option value="ascii" ${form.framing==="ascii"?"selected":""}>Modbus ASCII</option>
              </select>
            </div>
            <div class="field"><label>RS-485 direction</label>
              <select data-bind="discoverForm.rts_mode">
                <option value="off" ${form.rts_mode==="off"?"selected":""}>RTS left alone</option>
                <option value="toggle" ${form.rts_mode==="toggle"?"selected":""}>Toggle RTS while transmitting</option>
              </select>
            </div>
            <label class="check field wide"><input type="checkbox" data-bind="discoverForm.echo_suppress" ${form.echo_suppress ? "checked" : ""}/> Suppress local echo (the adapter copies transmitted bytes back)</label>
            <p class="field full muted">Silent gap between RTU frames at these settings: ${frameGapMs(form)} ms. That is 3.5 character times, or 1.75 ms above 19200 baud. The app waits at least that long, plus the delay below.</p>
          ` : ""}
          <div class="field"><label>Unit from</label><input type="number" data-bind="discoverForm.unit_start" value="${esc(form.unit_start)}" /></div>
          <div class="field"><label>Unit to</label><input type="number" data-bind="discoverForm.unit_end" value="${esc(form.unit_end)}" /></div>
          <div class="field"><label>Timeout (s)</label><input type="number" step="0.1" data-bind="discoverForm.timeout" value="${esc(form.timeout)}" /></div>
          <div class="field"><label>Delay (ms)</label><input type="number" data-bind="discoverForm.delay_ms" value="${esc(form.delay_ms)}" /></div>
          <div class="field"><label>Extra retries</label><input type="number" data-bind="discoverForm.retries" value="${esc(form.retries)}" /></div>
          <div class="field"><label>Stop after timeouts</label><input type="number" data-bind="discoverForm.stop_after_timeouts" value="${esc(form.stop_after_timeouts)}" /></div>
          <div class="field"><label>Test unit ID</label><input type="number" data-bind="discoverForm.test_unit" value="${esc(form.test_unit)}" /></div>
          <div class="field"><label>Test address</label><input type="number" data-bind="discoverForm.test_address" value="${esc(form.test_address)}" /></div>
          <label class="check field wide"><input type="checkbox" data-bind="discoverForm.then_scan" ${form.then_scan ? "checked" : ""}/> After discovery, scan registers and auto-match templates</label>
        </div>
        <div class="row-actions" style="margin-top:12px">
          <button class="btn" type="button" data-action="test-connection">Test connection</button>
          <button class="btn primary" type="button" data-action="discover-go">Discover</button>
        </div>
        <div id="test-result">${test}</div>
      </section>
      <section class="card">
        <div class="toolbar"><h2 style="margin-right:auto">Activity</h2><span id="job-status"></span>
          <button class="btn small" type="button" data-action="cancel-job">Cancel</button></div>
        <pre class="log" id="job-log"></pre>
      </section>
    </div>`;
}

function directLineCode(form) {
  const stop = Number(form.stopbits) === 2 ? "2" : "1";
  return `8${form.parity || "N"}${stop}`;
}

function lineLabel(form) {
  const stop = Number(form.stopbits) === 1.5 ? "1.5" : String(Number(form.stopbits) || 1);
  const frame = form.framing === "ascii" ? "ASCII" : "RTU";
  return `${form.baud} ${form.bytesize}${form.parity}${stop} ${frame}`;
}

async function paintDirect() {
  const token = render.token;
  let ports = [];
  try {
    ports = (await api("/api/serial-ports")).ports || [];
  } catch {
    ports = [];
  }
  if (!state.directInfo) {
    try {
      state.directInfo = await api("/api/direct");
    } catch (error) {
      state.directInfo = { headline: error.message, detail: "", wiring: {}, static_ip: { windows: [], macos: [] }, state: "no-interface" };
    }
  }
  if (token !== render.token) return;
  const names = new Set(ports.map((port) => port.device));
  const previous = state.seenSerialPorts;
  state.seenSerialPorts = names;
  state.freshPorts = previous ? ports.filter((port) => !previous.has(port.device)) : [];
  state.serialPorts = ports;
  const form = state.directForm;
  const info = state.directInfo || {};
  const serial = form.kind !== "ethernet";
  const wiringKey = form.kind === "ethernet" ? "ethernet" : form.kind === "rs232" ? "rs232" : "rs485";
  const wiring = (info.wiring || {})[wiringKey] || { title: "", points: [] };
  const freshNote = state.freshPorts.length
    ? `<div class="note"><strong>Just plugged in</strong>${state.freshPorts.map((port) => esc(port.device + (port.description ? " — " + port.description : ""))).join("<br>")}</div>`
    : "";
  const portButtons = ports.map((port) => {
    const fresh = state.freshPorts.some((item) => item.device === port.device);
    const label = port.description && port.description !== port.device ? `${port.device} — ${port.description}` : port.device;
    const mark = fresh ? `<span class="badge">just plugged in</span>` : "";
    return `<button type="button" class="${form.serial_port === port.device ? "active" : ""} ${fresh ? "fresh" : ""}" data-action="pick-port" data-port="${esc(port.device)}">${esc(label)}${mark}</button>`;
  }).join("");
  const steps = info.static_ip || { windows: [], macos: [] };
  const stepList = (items) => `<ol>${(items || []).map((item) => `<li>${esc(item)}</li>`).join("")}</ol>`;
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <section class="card">
        <h2>One device, one cable</h2>
        <p class="muted">The laptop is plugged straight into the device. Nothing here writes, and unit 0 (broadcast) is never sent. After it answers, scan, label, and report it the same way as a device found on the network.</p>
        <div class="kinds" style="margin-top:12px">
          ${[
            ["rs232", "RS-232", "Serial, point to point."],
            ["rs485_2", "RS-485 2-wire", "Half duplex. RTS toggles the driver."],
            ["rs485_4", "RS-485 4-wire", "Separate transmit and receive pairs."],
            ["ethernet", "Ethernet", "Straight cable. No switch, no DHCP."],
          ].map(([id, title, text]) => `
            <button type="button" class="${form.kind === id ? "active" : ""}" data-action="set-direct-kind" data-kind="${id}">
              <strong>${title}</strong><span>${text}</span>
            </button>`).join("")}
        </div>
      </section>
      ${serial ? `
      <section class="card">
        <div class="toolbar"><h2 style="margin-right:auto">Serial port</h2>
          <button class="btn small" type="button" data-action="refresh-ports">Refresh ports</button></div>
        <p class="muted">Windows shows COMx. macOS: open <span class="mono">/dev/cu.*</span>, not <span class="mono">/dev/tty.*</span>. The description is the adapter the operating system reports.</p>
        ${freshNote}
        <div class="port-list kinds">${portButtons || `<p class="muted">No serial port is visible. Plug in the adapter and refresh.</p>`}</div>
        <div class="field" style="margin-top:12px"><label>Or type a name</label><input data-bind="directForm.serial_port" value="${esc(form.serial_port)}" placeholder="COM3 or /dev/cu.usbserial-1" /></div>
        ${form.remembered ? `<p class="note">${esc(form.remembered)}</p>` : ""}
        <div class="fields" style="margin-top:12px">
          <div class="field"><label>Baud</label>
            <select data-bind="directForm.baud">${[9600,19200,38400,57600,115200,4800,2400,1200].map((b) => `<option value="${b}" ${Number(form.baud)===b?"selected":""}>${b}</option>`).join("")}</select>
          </div>
          <div class="field"><label>Parity / stop</label>
            <select id="direct-line" data-line>
              ${["8N1","8E1","8O1","8N2"].map((item) => `<option value="${item}" ${directLineCode(form)===item?"selected":""}>${item}</option>`).join("")}
            </select>
          </div>
          <div class="field"><label>Framing</label>
            <select data-bind="directForm.framing">
              <option value="rtu" ${form.framing==="rtu"?"selected":""}>Modbus RTU</option>
              <option value="ascii" ${form.framing==="ascii"?"selected":""}>Modbus ASCII</option>
            </select>
          </div>
          <div class="field"><label>Slave ID for a manual connect</label><input type="number" data-bind="directForm.unit_id" value="${esc(form.unit_id)}" /></div>
          <label class="check field wide"><input type="checkbox" data-bind="directForm.echo_suppress" ${form.echo_suppress ? "checked" : ""}/> Suppress local echo</label>
        </div>
        <p class="muted">Auto-detect tries 9600, 19200, 38400, 57600, 115200, 4800, then 2400; 8N1, 8E1, 8O1, 8N2; RTU then ASCII; slave 1, 2, and 247 before the rest. It stops at the first answer. You can cancel.</p>
        <div class="row-actions">
          <button class="btn primary" type="button" data-action="direct-auto">Auto-detect</button>
          <button class="btn" type="button" data-action="direct-manual">Connect with these settings</button>
        </div>
      </section>` : `
      <section class="card">
        <h2>Ethernet, no DHCP</h2>
        <div class="${info.can_scan_subnet ? "note" : "caution"}">
          <strong>${esc(info.headline || "")}</strong>
          ${esc(info.detail || "")}
        </div>
        <div class="fields" style="margin-top:12px">
          <div class="field wide"><label>Device IP</label><input data-bind="directForm.host" value="${esc(form.host)}" placeholder="192.168.1.1" /></div>
        </div>
        <div class="row-actions">
          <button class="btn" type="button" data-action="direct-ethernet" data-mode="subnet" ${info.can_scan_subnet ? "" : "disabled"}>Scan this subnet</button>
          <button class="btn" type="button" data-action="direct-ethernet" data-mode="factory" ${info.state === "usable" ? "" : "disabled"}>Factory addresses on this subnet</button>
          <button class="btn primary" type="button" data-action="direct-ethernet" data-mode="host">Connect to this IP</button>
        </div>
        <p class="muted">Factory addresses are single hosts such as 192.168.1.1, 192.168.0.1, and 10.0.0.1, on port 502, and only when they are on the laptop's current subnet. The app does not change the computer's IP address.</p>
        <h3>Set a static IP</h3>
        <div class="grid two">
          <div><strong>Windows</strong>${stepList(steps.windows)}</div>
          <div><strong>macOS</strong>${stepList(steps.macos)}</div>
        </div>
        <button class="btn small" type="button" data-action="refresh-direct">Refresh link status</button>
      </section>`}
      <section class="card">
        <h2>Wiring</h2>
        <details class="wiring" open>
          <summary>${esc(wiring.title || "Cable")}</summary>
          <ul>${(wiring.points || []).map((point) => `<li>${esc(point)}</li>`).join("")}</ul>
        </details>
      </section>
      <section class="card">
        <div class="toolbar"><h2 style="margin-right:auto">Activity</h2><span id="job-status"></span>
          <button class="btn small" type="button" data-action="cancel-job">Cancel</button></div>
        <pre class="log" id="job-log"></pre>
      </section>
    </div>`;
  if (state.portWatch) clearInterval(state.portWatch);
  state.portWatch = setInterval(() => { watchPorts(); }, 2000);
}

async function watchPorts() {
  if (route().name !== "direct" || state.directForm.kind === "ethernet") return;
  let ports = [];
  try {
    ports = (await api("/api/serial-ports")).ports || [];
  } catch {
    return;
  }
  const previous = state.seenSerialPorts || new Set();
  const names = ports.map((port) => port.device);
  const changed = names.length !== previous.size || names.some((name) => !previous.has(name));
  if (!changed) return;
  await paintDirect();
}

function applyDirectLine(value) {
  const match = String(value || "8N1").match(/^8([NEO])([12])$/);
  state.directForm.bytesize = 8;
  state.directForm.parity = match ? match[1] : "N";
  state.directForm.stopbits = match && match[2] === "2" ? 2 : 1;
}

async function paintDevices() {
  const token = render.token;
  state.devices = await api("/api/devices");
  if (token !== render.token) return;
  document.getElementById("top-actions").innerHTML = `
    <button class="btn" type="button" data-action="match-all">Auto-match templates</button>
    <button class="btn primary" type="button" data-action="scan-all">Scan every device</button>`;
  const rows = state.devices.map((device) => `
    <tr>
      <td><button class="btn small" type="button" data-action="open-map" data-id="${device.id}">${esc(device.label)}</button></td>
      <td class="mono">${esc(device.connection)}</td>
      <td>${esc(device.vendor || "—")}</td>
      <td class="mono">${esc(device.product_code || "—")}</td>
      <td>${esc(device.model || "—")}</td>
      <td>${device.identity_supported ? pill("identified") : pill("no ID")}</td>
      <td>${esc(device.template_name || "—")}</td>
      <td>${pill(device.scan_status)}${device.scan ? `<div class="muted">${device.scan.good} points · ${device.scan.requests} reads</div>` : ""}</td>
      <td><button class="btn small" type="button" data-action="delete-device" data-id="${device.id}">Remove</button></td>
    </tr>`).join("");
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <section class="card" id="job-card">
        <div class="toolbar"><strong>Activity</strong><span id="job-status"></span>
          <button class="btn small" type="button" data-action="cancel-job">Cancel</button></div>
        <pre class="log" id="job-log"></pre>
      </section>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Device</th><th>Address</th><th>Vendor</th><th>Product</th><th>Model</th><th>Identity</th><th>Template</th><th>Scan</th><th></th></tr></thead>
          <tbody>${rows || `<tr><td colspan="9" class="empty">No devices yet. Discover the simulator, or a range on the building network.</td></tr>`}</tbody>
        </table>
      </div>
    </div>`;
}

async function paintMap(id) {
  const token = render.token;
  state.devices = state.devices.length ? state.devices : await api("/api/devices");
  if (token !== render.token) return;
  if (!id && state.devices[0]) id = state.devices[0].id;
  if (!id) {
    document.getElementById("view").innerHTML = `<div class="empty">Discover a device first.</div>`;
    return;
  }
  const mapped = await api("/api/devices/" + id + "/map");
  if (token !== render.token) return;
  state.mapDevice = mapped.device;
  state.summary = mapped.summary;
  state.rows = mapped.rows;
  state.templates = await api("/api/templates");
  if (token !== render.token) return;
  const device = mapped.device;
  const summary = mapped.summary;
  const options = [`<option value="">No template</option>`].concat(state.templates.map((template) =>
    `<option value="${template.id}" ${template.id === device.template_id ? "selected" : ""}>${esc(template.name)}</option>`
  )).join("");
  const scan = state.scanForm;
  document.getElementById("top-actions").innerHTML = `
    <button class="btn" type="button" data-action="match-device">Auto-match</button>
    <button class="btn primary" type="button" data-action="scan-device">Scan this device</button>`;
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <section class="card">
        <div class="toolbar">
          <div class="field" style="min-width:220px"><label>Label</label>
            <input id="device-label" value="${esc(device.label)}" /></div>
          <button class="btn" type="button" data-action="save-label">Save label</button>
          <div class="field" style="min-width:260px"><label>Template</label>
            <select id="template-select">${options}</select></div>
          <button class="btn" type="button" data-action="assign-template">Assign</button>
        </div>
        <p class="muted">${esc(device.connection)} · ${esc(device.vendor || "No vendor")} ${esc(device.product_code || "")} ${esc(device.revision ? "rev " + device.revision : "")}</p>
        <p style="margin-top:8px">${summary ? `${summary.good} addresses responded · ${summary.absent} empty · ${summary.unsupported} unsupported · ${summary.errors} errors · ${summary.requests} requests` : "Not scanned yet."}</p>
      </section>
      <section class="card">
        <h3>Scan ranges</h3>
        <div class="fields" style="margin-top:10px">
          ${rangeRow("coil", "Coils FC01", scan)}
          ${rangeRow("discrete", "Discrete FC02", scan)}
          ${rangeRow("input", "Inputs FC04", scan)}
          ${rangeRow("holding", "Holding FC03", scan)}
          <div class="field"><label>Chunk</label><input type="number" data-bind="scanForm.chunk" value="${esc(scan.chunk)}" /></div>
          <div class="field"><label>Timeout (s)</label><input type="number" step="0.1" data-bind="scanForm.timeout" value="${esc(scan.timeout)}" /></div>
          <div class="field"><label>Retries</label><input type="number" data-bind="scanForm.retries" value="${esc(scan.retries)}" /></div>
          <div class="field"><label>Delay (ms)</label><input type="number" data-bind="scanForm.delay_ms" value="${esc(scan.delay_ms)}" /></div>
        </div>
        <div class="toolbar" style="margin-top:10px"><span id="job-status"></span><button class="btn small" type="button" data-action="cancel-job">Cancel</button></div>
        <pre class="log" id="job-log"></pre>
      </section>
      <div class="toolbar">
        <strong>${state.rows.length} rows</strong>
        <span class="muted">Holding 15 on the air handler is left unlabeled on purpose — the manual did not name it.</span>
        <button class="btn" type="button" data-action="decode-map">Decode</button>
        <button class="btn primary" type="button" data-action="save-map-template">Save labels as template</button>
      </div>
      <div class="table-wrap">${mapTable()}</div>
    </div>`;
}

function rangeRow(key, label, scan) {
  return `
    <label class="check"><input type="checkbox" data-bind="scanForm.${key}" ${scan[key] ? "checked" : ""}/> ${label}</label>
    <div class="field"><label>Start</label><input type="number" data-bind="scanForm.${key}Start" value="${esc(scan[key + "Start"])}" /></div>
    <div class="field"><label>Count</label><input type="number" data-bind="scanForm.${key}Count" value="${esc(scan[key + "Count"])}" /></div>
    <div></div>`;
}

function mapTable() {
  const deviceId = state.mapDevice.id;
  const body = state.rows.map((row, index) => {
    const key = selectionKey(deviceId, row);
    const checked = state.selected.has(key) ? "checked" : "";
    return `<tr>
      <td><input type="checkbox" data-action="toggle-row" data-index="${index}" ${checked} /></td>
      <td><input data-point-field="name" data-index="${index}" value="${esc(row.name)}" placeholder="${esc(suggestedName(row))}" /></td>
      <td class="mono">${esc(row.function)}</td>
      <td class="mono">${esc(row.reference)}<div class="muted">${esc(row.address)}</div></td>
      <td><select data-point-field="data_type" data-index="${index}">${["bool","bit","int16","uint16","int32","uint32","float32"].map((t) => `<option ${row.data_type===t?"selected":""}>${t}</option>`).join("")}</select></td>
      <td><select data-point-field="word_order" data-index="${index}">${["ABCD","CDAB","BADC","DCBA"].map((t) => `<option ${ (row.word_order||"ABCD")===t?"selected":""}>${t}</option>`).join("")}</select></td>
      <td><input type="number" step="any" data-point-field="scale" data-index="${index}" value="${esc(row.scale)}" /></td>
      <td><input data-point-field="units" data-index="${index}" value="${esc(row.units)}" /></td>
      <td><input type="number" data-point-field="bit" data-index="${index}" value="${row.bit ?? ""}" /></td>
      <td class="mono">${esc((row.raw || []).join(","))}</td>
      <td class="mono">${esc(row.value || "—")}</td>
      <td>${pill(row.labeled ? row.quality : "raw")}</td>
    </tr>`;
  }).join("");
  return `<table>
    <thead><tr><th></th><th>Name</th><th>Table</th><th>Address</th><th>Type</th><th>Order</th><th>Scale</th><th>Units</th><th>Bit</th><th>Raw</th><th>Value</th><th></th></tr></thead>
    <tbody>${body || `<tr><td colspan="12" class="empty">Scan the device to see which addresses answer.</td></tr>`}</tbody>
  </table>`;
}

async function paintTemplates(id) {
  const token = render.token;
  state.templates = await api("/api/templates");
  if (token !== render.token) return;
  let editor = `<div class="empty">Select a template to edit it, or import a CSV / Excel file from a vendor manual.</div>`;
  if (id) {
    const template = await api("/api/templates/" + id);
    if (token !== render.token) return;
    state.template = template;
    state.rows = template.points.map((point) => ({ ...point }));
    editor = templateEditor(template);
  }
  const list = state.templates.map((template) => `
    <button class="list-btn ${id === template.id ? "active" : ""}" type="button" data-nav="template/${template.id}">
      <strong>${esc(template.name)}</strong>
      <div class="muted">${esc(template.vendor || "No vendor")} · ${esc(template.product_code || "no product code")} · ${template.point_count} points</div>
    </button>`).join("");
  document.getElementById("top-actions").innerHTML = `<button class="btn" type="button" data-action="new-template">New template</button>`;
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <section class="card">
        <h2>Import</h2>
        <p class="muted">CSV or Excel. A <span class="mono"># vendor:</span> comment, or a Meta sheet, sets the identity used for auto-match. Columns: name, function, address, data_type, word_order, scale, offset, units, bit, description.</p>
        <form id="import-form" class="toolbar" style="margin-top:10px">
          <input type="file" name="file" accept=".csv,.xlsx,.xlsm,text/csv" required />
          <input name="name" placeholder="Template name" />
          <input name="vendor" placeholder="Vendor" />
          <input name="product_code" placeholder="Product code" />
          <button class="btn primary" type="submit">Import</button>
        </form>
      </section>
      <div class="split">
        <section class="card">${list || `<div class="empty">No templates.</div>`}</section>
        <section class="card">${editor}</section>
      </div>
    </div>`;
  const form = document.getElementById("import-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    try {
      const created = await api("/api/templates/import", { method: "POST", body: data });
      toast("Imported " + created.name);
      go("template/" + created.id);
    } catch (error) {
      toast(error.message);
    }
  });
}

function templateEditor(template) {
  const body = state.rows.map((row, index) => `<tr>
    <td><input data-point-field="name" data-index="${index}" value="${esc(row.name)}" /></td>
    <td><select data-point-field="function" data-index="${index}">${["coil","discrete","input","holding"].map((t) => `<option ${row.function===t?"selected":""}>${t}</option>`).join("")}</select></td>
    <td><input type="number" data-point-field="address" data-index="${index}" value="${esc(row.address)}" /></td>
    <td><select data-point-field="data_type" data-index="${index}">${["bool","bit","int16","uint16","int32","uint32","float32"].map((t) => `<option ${row.data_type===t?"selected":""}>${t}</option>`).join("")}</select></td>
    <td><select data-point-field="word_order" data-index="${index}">${["ABCD","CDAB","BADC","DCBA"].map((t) => `<option ${(row.word_order||"ABCD")===t?"selected":""}>${t}</option>`).join("")}</select></td>
    <td><input type="number" step="any" data-point-field="scale" data-index="${index}" value="${esc(row.scale)}" /></td>
    <td><input type="number" step="any" data-point-field="offset" data-index="${index}" value="${esc(row.offset || 0)}" /></td>
    <td><input data-point-field="units" data-index="${index}" value="${esc(row.units)}" /></td>
    <td><input type="number" data-point-field="bit" data-index="${index}" value="${row.bit ?? ""}" /></td>
    <td><button class="btn small" type="button" data-action="delete-template-row" data-index="${index}">Delete</button></td>
  </tr>`).join("");
  return `
    <div class="fields">
      <div class="field"><label>Name</label><input id="tpl-name" value="${esc(template.name)}" /></div>
      <div class="field"><label>Vendor</label><input id="tpl-vendor" value="${esc(template.vendor)}" /></div>
      <div class="field"><label>Product code</label><input id="tpl-product" value="${esc(template.product_code)}" /></div>
      <div class="field"><label>Model</label><input id="tpl-model" value="${esc(template.model)}" /></div>
    </div>
    <div class="toolbar" style="margin-top:10px">
      <button class="btn" type="button" data-action="add-template-row">Add point</button>
      <button class="btn primary" type="button" data-action="save-template">Save</button>
      <a class="btn" href="/api/templates/${template.id}/export?fmt=csv">CSV</a>
      <a class="btn" href="/api/templates/${template.id}/export?fmt=xlsx">Excel</a>
      <button class="btn" type="button" data-action="delete-template" data-id="${template.id}">Delete</button>
    </div>
    <div class="table-wrap" style="margin-top:8px"><table>
      <thead><tr><th>Name</th><th>Function</th><th>Address</th><th>Type</th><th>Order</th><th>Scale</th><th>Offset</th><th>Units</th><th>Bit</th><th></th></tr></thead>
      <tbody>${body}</tbody>
    </table></div>`;
}

async function paintPoints() {
  const token = render.token;
  state.points = await api("/api/points");
  if (token !== render.token) return;
  const devices = [...new Map(state.points.map((point) => [point.device_id, point.device_label])).entries()];
  document.getElementById("top-actions").innerHTML = `<span class="muted">${state.selected.size} selected</span>`;
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <div class="toolbar">
        <input type="search" id="point-filter" placeholder="Search name, unit, address" value="${esc(state.filter)}" />
        <select id="device-filter">
          <option value="">All devices</option>
          ${devices.map(([id, label]) => `<option value="${id}" ${String(state.deviceFilter)===String(id)?"selected":""}>${esc(label)}</option>`).join("")}
        </select>
        <label class="check"><input type="checkbox" id="selected-only" ${state.selectedOnly ? "checked" : ""}/> Selected only</label>
        <button class="btn small" type="button" data-action="select-visible">Select visible</button>
        <button class="btn small" type="button" data-action="clear-selection">Clear</button>
      </div>
      <div class="card">
        <div class="toolbar">
          <input id="profile-name" placeholder="Profile name" value="Monthly mechanical points" />
          <button class="btn primary" type="button" data-action="save-profile">Save report profile</button>
        </div>
        <p class="muted">A profile is the set of points you want again next month. Live values are read when you export, not stored as history.</p>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th></th><th>Device</th><th>Point</th><th>Address</th><th>Type</th><th>Last scan</th><th>Units</th><th></th></tr></thead>
        <tbody id="point-rows"></tbody>
      </table></div>
    </div>`;
  refreshPointTable();
  document.getElementById("point-filter").addEventListener("input", (event) => {
    state.filter = event.target.value;
    refreshPointTable();
  });
  document.getElementById("device-filter").addEventListener("change", (event) => {
    state.deviceFilter = event.target.value;
    refreshPointTable();
  });
  document.getElementById("selected-only").addEventListener("change", (event) => {
    state.selectedOnly = event.target.checked;
    refreshPointTable();
  });
}

function refreshPointTable() {
  const body = document.getElementById("point-rows");
  if (!body) return;
  const filtered = filteredPoints();
  const count = document.querySelector(".top-actions .muted");
  if (count) count.textContent = `${state.selected.size} selected`;
  if (!state.points.length) {
    body.innerHTML = `<tr><td colspan="8" class="empty">Scan a device to fill this list.</td></tr>`;
    return;
  }
  if (!filtered.length) {
    body.innerHTML = `<tr><td colspan="8" class="empty">Nothing matches that filter.</td></tr>`;
    return;
  }
  body.innerHTML = filtered.map((row) => {
    const key = selectionKey(row.device_id, row);
    return `<tr>
      <td><input type="checkbox" data-action="toggle-point" data-key="${esc(key)}" ${state.selected.has(key) ? "checked" : ""} /></td>
      <td>${esc(row.device_label)}<div class="muted">unit ${esc(row.unit_id)}</div></td>
      <td>${esc(suggestedName(row))}</td>
      <td class="mono">${esc(row.function)} ${esc(row.reference)}</td>
      <td class="mono">${esc(row.data_type)}${row.bit !== null && row.bit !== undefined ? " ." + esc(row.bit) : ""}</td>
      <td class="mono">${esc(row.value || "—")}</td>
      <td>${esc(row.units || "")}</td>
      <td>${pill(row.labeled ? row.quality : "raw")}</td>
    </tr>`;
  }).join("");
}

function filteredPoints() {
  const query = state.filter.trim().toLowerCase();
  return state.points.filter((point) => {
    if (state.deviceFilter && String(point.device_id) !== String(state.deviceFilter)) return false;
    if (state.selectedOnly && !state.selected.has(selectionKey(point.device_id, point))) return false;
    if (!query) return true;
    const hay = [point.device_label, point.name, suggestedName(point), point.function, point.reference, point.address, point.units, point.unit_id].join(" ").toLowerCase();
    return hay.includes(query);
  });
}

async function paintReport(id) {
  const token = render.token;
  state.profiles = await api("/api/profiles");
  if (token !== render.token) return;
  state.settings = await api("/api/settings");
  const chosen = id || state.reportForm.profileId || (state.profiles[0] && state.profiles[0].id);
  state.profile = chosen ? await api("/api/profiles/" + chosen) : null;
  if (token !== render.token) return;
  state.reportForm.profileId = chosen || "";
  if (state.profile && !state.reportForm.title) state.reportForm.title = state.profile.name;
  const options = state.profiles.map((profile) =>
    `<option value="${profile.id}" ${profile.id === Number(chosen) ? "selected" : ""}>${esc(profile.name)} · ${profile.point_count}</option>`
  ).join("");
  const points = state.profile ? state.profile.points : [];
  const body = points.map((point) => `<tr>
    <td>${esc(point.device_label)}</td>
    <td>${esc(point.name)}</td>
    <td class="mono">${esc(point.function)} ${point.address}</td>
    <td class="mono">${esc(point.last_value || "—")}</td>
    <td>${esc(point.units || "")}</td>
    <td>${pill(point.last_quality || "not read")}</td>
    <td class="mono">${esc(point.last_read_at || "")}</td>
  </tr>`).join("");
  document.getElementById("view").innerHTML = `
    <div class="stack">
      <section class="card">
        <div class="fields">
          <div class="field wide"><label>Profile</label><select id="report-profile">${options || `<option value="">No profiles yet</option>`}</select></div>
          <div class="field wide"><label>Report title</label><input id="report-title" value="${esc(state.reportForm.title)}" /></div>
          <div class="field"><label>Site</label><input id="report-site" value="${esc(state.settings.site_name)}" /></div>
          <div class="field"><label>Prepared by</label><input id="report-by" value="${esc(state.settings.prepared_by)}" /></div>
          <div class="field full"><label>Notes</label><textarea id="report-notes">${esc(state.reportForm.notes)}</textarea></div>
          <div class="field wide"><label>Logo (PNG or JPEG, optional)</label><input type="file" id="logo-file" accept="image/png,image/jpeg" /></div>
          <label class="check"><input type="checkbox" id="read-first" checked /> Read live values before export</label>
        </div>
        <div class="row-actions" style="margin-top:12px">
          <button class="btn" type="button" data-action="upload-logo">Upload logo</button>
          <button class="btn" type="button" data-action="read-profile">Read live</button>
          <button class="btn primary" type="button" data-action="download-pdf">Download PDF</button>
          <button class="btn" type="button" data-action="download-csv">Download CSV</button>
          ${state.profile ? `<button class="btn" type="button" data-action="delete-profile" data-id="${state.profile.id}">Delete profile</button>` : ""}
        </div>
      </section>
      <div class="table-wrap"><table>
        <thead><tr><th>Device</th><th>Point</th><th>Address</th><th>Value</th><th>Units</th><th>Quality</th><th>Read at</th></tr></thead>
        <tbody>${body || `<tr><td colspan="7" class="empty">Save a point selection, then read it.</td></tr>`}</tbody>
      </table></div>
    </div>`;
  const select = document.getElementById("report-profile");
  if (select) select.addEventListener("change", () => go("report/" + select.value));
}

function harvestRows() {
  document.querySelectorAll("[data-point-field]").forEach((input) => {
    const index = Number(input.dataset.index);
    const key = input.dataset.pointField;
    if (!state.rows[index]) return;
    let value = input.value;
    if (input.type === "number") value = input.value === "" ? "" : Number(input.value);
    state.rows[index][key] = value;
  });
}

function scanRanges() {
  const form = state.scanForm;
  const ranges = [];
  for (const key of ["coil", "discrete", "input", "holding"]) {
    if (!form[key]) continue;
    ranges.push({ function: key, start: Number(form[key + "Start"]), count: Number(form[key + "Count"]) });
  }
  return ranges;
}

function reportBody() {
  return {
    title: document.getElementById("report-title")?.value || "",
    site_name: document.getElementById("report-site")?.value || "",
    prepared_by: document.getElementById("report-by")?.value || "",
    notes: document.getElementById("report-notes")?.value || "",
    read_first: document.getElementById("read-first")?.checked ?? true,
    timeout: 1,
    retries: 0,
    delay_ms: 15,
  };
}

async function download(path, body, fallback) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let message = response.statusText;
    try { message = detailOf(await response.json()); } catch { /* keep status */ }
    throw new Error(message);
  }
  const blob = await response.blob();
  const match = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") || "");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = match ? match[1] : fallback;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
}

function connectionBody() {
  const form = state.discoverForm;
  const serial = serialKind(form.kind);
  return {
    transport: form.kind,
    framing: serial ? form.framing : (form.kind === "rtu_tcp" ? "rtu" : "socket"),
    hosts: form.hosts,
    port: form.kind === "rtu_tcp" ? Number(form.gateway_port) : Number(form.port),
    serial_port: form.serial_port,
    baud: Number(form.baud),
    parity: form.parity,
    stopbits: Number(form.stopbits),
    bytesize: Number(form.bytesize),
    rts_mode: serial ? form.rts_mode : "off",
    echo_suppress: Boolean(form.echo_suppress),
    unit_start: Number(form.unit_start),
    unit_end: Number(form.unit_end),
    timeout: Number(form.timeout),
    retries: Number(form.retries || 0),
    delay_ms: Number(form.delay_ms),
    stop_after_timeouts: Number(form.stop_after_timeouts),
    then_scan: Boolean(form.then_scan),
    then_match: true,
    chunk: 32,
    test_unit: Number(form.test_unit || 1),
    test_address: Number(form.test_address || 0),
    test_function: "holding",
  };
}

function scheduleUpdateCheck() {
  if (state.updateStarted) {
    paintUpdateChrome();
    return;
  }
  state.updateStarted = true;
  api("/api/settings").then((settings) => {
    const pill = document.getElementById("version-pill");
    if (pill && !state.update) pill.textContent = "Check for updates";
    if (settings.check_updates_on_startup === false) return null;
    return api("/api/updates");
  }).then((status) => {
    if (!status) return;
    state.update = status;
    paintUpdateChrome();
  }).catch(() => {});
}

function paintUpdateChrome() {
  const pill = document.getElementById("version-pill");
  if (pill && state.update) pill.textContent = "v" + state.update.current;
  const banner = document.getElementById("update-banner");
  if (!banner || !state.update) return;
  if (!state.update.update_available) {
    banner.hidden = true;
    banner.innerHTML = "";
    return;
  }
  const downloads = state.update.downloads || {};
  const link = downloads.for_this_computer || downloads.windows || downloads.macos || downloads.url || "";
  banner.hidden = false;
  banner.innerHTML = `
    <strong>Version ${esc(state.update.latest)} is available.</strong>
    <p>${esc(state.update.notes || state.update.message || "")}</p>
    <div class="row-actions" style="margin-top:8px">
      <button class="btn primary" type="button" data-action="apply-update" ${state.update.busy ? "disabled" : ""}>Update now</button>
      ${link ? `<a class="btn" href="${esc(link)}">Download</a>` : ""}
    </div>
    ${state.update.busy ? `<p>A scan is running. Update waits until it finishes.</p>` : ""}`;
}

const actions = {
  async "save-settings"() {
    state.settings = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        site_name: document.querySelector('[data-bind="settings.site_name"]').value,
        prepared_by: document.querySelector('[data-bind="settings.prepared_by"]').value,
      }),
    });
    toast("Site saved");
  },
  async "save-update-settings"() {
    const body = {
      check_updates_on_startup: document.getElementById("check-on-startup").checked,
      update_manifest_url: document.getElementById("manifest-url").value,
    };
    const token = document.getElementById("manifest-token").value;
    if (document.getElementById("clear-token")?.checked) body.update_manifest_token = "";
    else if (token) body.update_manifest_token = token;
    state.settings = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    toast("Update settings saved");
    await render();
  },
  async "check-updates"() {
    state.update = await api("/api/updates");
    paintUpdateChrome();
    toast(state.update.message || (state.update.update_available ? "Update available" : "Up to date"));
  },
  async "apply-update"() {
    if (state.update && state.update.busy) {
      throw new Error("A discovery or scan is still running. Let it finish, or cancel it, before updating.");
    }
    const result = await api("/api/updates/apply", { method: "POST" });
    toast(result.message || "Updating");
  },
  async "sim-start"() { await api("/api/simulator/start", { method: "POST" }); await render(); },
  async "sim-stop"() { await api("/api/simulator/stop", { method: "POST" }); await render(); },
  async "toggle-sim"() {
    if (state.simulator?.running) await actions["sim-stop"]();
    else await actions["sim-start"]();
  },
  async "demo-scan"() {
    if (!state.simulator?.running) await api("/api/simulator/start", { method: "POST" });
    await refreshSim();
    state.discoverForm.kind = "tcp";
    state.discoverForm.hosts = "127.0.0.1";
    state.discoverForm.port = state.simulator.port;
    state.discoverForm.unit_start = 1;
    state.discoverForm.unit_end = 16;
    state.discoverForm.timeout = 0.6;
    state.discoverForm.retries = 0;
    state.discoverForm.delay_ms = 10;
    state.discoverForm.stop_after_timeouts = 0;
    state.discoverForm.then_scan = true;
    go("discover");
    await actions["discover-go"]();
  },
  async "set-direct-kind"(button) {
    state.directForm.kind = button.dataset.kind;
    if (button.dataset.kind === "rs485_2") state.directForm.rts_mode = "toggle";
    if (button.dataset.kind === "rs232" || button.dataset.kind === "rs485_4") state.directForm.rts_mode = "off";
    await paintDirect();
  },
  async "refresh-ports"() { await paintDirect(); },
  async "refresh-direct"() {
    state.directInfo = null;
    await paintDirect();
  },
  async "pick-port"(button) {
    state.directForm.serial_port = button.dataset.port;
    const memory = await api("/api/direct/serial-memory?port=" + encodeURIComponent(button.dataset.port));
    const saved = memory.remembered;
    if (saved) {
      state.directForm.baud = saved.baud;
      state.directForm.parity = saved.parity;
      state.directForm.stopbits = saved.stopbits;
      state.directForm.bytesize = saved.bytesize;
      state.directForm.framing = saved.framing || "rtu";
      state.directForm.unit_id = saved.unit_id;
      state.directForm.rts_mode = saved.rts_mode;
      state.directForm.echo_suppress = !!saved.echo_suppress;
      if (saved.kind) state.directForm.kind = saved.kind;
      state.directForm.remembered = `Last time ${saved.serial_port} answered at ${saved.baud} ${saved.bytesize}${saved.parity}${Number(saved.stopbits) === 2 ? 2 : 1} ${saved.framing === "ascii" ? "ASCII" : "RTU"}, slave ${saved.unit_id}.`;
    } else {
      state.directForm.remembered = "";
    }
    await paintDirect();
  },
  async "direct-auto"() {
    await runDirectSerial("auto");
  },
  async "direct-manual"() {
    applyDirectLine(document.getElementById("direct-line")?.value);
    await runDirectSerial("manual");
  },
  async "direct-ethernet"(button) {
    const mode = button.dataset.mode || "host";
    const job = await api("/api/direct/ethernet", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        host: state.directForm.host,
        port: 502,
        timeout: 0.4,
        connect_timeout: 0.3,
        delay_ms: 40,
      }),
    });
    state.job = job;
    paintJob();
    const finished = await watchJob(job.id);
    if (finished.status === "error") throw new Error(finished.error || "Direct connect failed");
    toast(finished.result?.count ? `Found ${finished.result.count}` : "No device answered");
    if (finished.result?.count) go("devices");
    else await paintDirect();
  },
  "set-kind"(button) {
    const kind = button.dataset.kind;
    state.discoverForm.kind = kind;
    if (kind === "rs485_2") state.discoverForm.rts_mode = "toggle";
    if (kind === "rs232" || kind === "rs485_4") state.discoverForm.rts_mode = "off";
    state.testResult = null;
    paintDiscover();
  },
  async "test-connection"() {
    state.testResult = await api("/api/connections/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(connectionBody()),
    });
    const slot = document.getElementById("test-result");
    if (!slot) {
      await paintDiscover();
      return;
    }
    const result = state.testResult;
    slot.innerHTML = `<div class="${result.ok ? "note" : "caution"}" style="margin-top:12px"><strong>${esc(result.title)}</strong>${esc(result.message)}${result.hint ? `<div style="margin-top:6px">${esc(result.hint)}</div>` : ""}</div>`;
  },
  async "discover-go"() {
    const job = await api("/api/discover", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(connectionBody()),
    });
    state.job = job;
    if (route().name !== "discover") go("discover");
    else paintJob();
    const finished = await watchJob(job.id);
    if (finished.status === "error") throw new Error(finished.error || "Discovery failed");
    toast(`Found ${finished.result?.count ?? 0} devices`);
    go("devices");
  },
  async "cancel-job"() {
    if (!state.job || state.job.status !== "running") return;
    state.job = await api("/api/jobs/" + state.job.id + "/cancel", { method: "POST" });
    paintJob();
  },
  "open-map"(button) { go("map/" + button.dataset.id); },
  async "delete-device"(button) {
    if (!confirm("Remove this device from the survey?")) return;
    await api("/api/devices/" + button.dataset.id, { method: "DELETE" });
    await render();
  },
  async "scan-all"() {
    const job = await api("/api/devices/scan-all", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chunk: 32, timeout: 0.8, retries: 0, delay_ms: 15 }),
    });
    state.job = job;
    paintJob();
    const finished = await watchJob(job.id);
    if (finished.status === "error") throw new Error(finished.error || "Scan failed");
    toast("Scan finished");
    await render();
  },
  async "match-all"() {
    const result = await api("/api/devices/auto-match", { method: "POST" });
    toast(`Matched ${result.matched}, ambiguous ${result.ambiguous}, unmatched ${result.none}`);
    await render();
  },
  async "scan-device"() {
    const id = state.mapDevice.id;
    const job = await api(`/api/devices/${id}/scan`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ranges: scanRanges(),
        chunk: Number(state.scanForm.chunk),
        timeout: Number(state.scanForm.timeout),
        retries: Number(state.scanForm.retries),
        delay_ms: Number(state.scanForm.delay_ms),
      }),
    });
    state.job = job;
    paintJob();
    const finished = await watchJob(job.id);
    if (finished.status === "error") throw new Error(finished.error || "Scan failed");
    toast("Scan finished");
    await render();
  },
  async "match-device"() {
    const result = await api(`/api/devices/${state.mapDevice.id}/auto-match`, { method: "POST" });
    toast(result.status === "matched" ? `Matched ${result.template_name}` : `No single template (${result.status})`);
    await render();
  },
  async "save-label"() {
    const label = document.getElementById("device-label").value;
    await api("/api/devices/" + state.mapDevice.id, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label }),
    });
    toast("Label saved");
    await render();
  },
  async "assign-template"() {
    const value = document.getElementById("template-select").value;
    const body = value ? { template_id: Number(value) } : { clear_template: true };
    await api("/api/devices/" + state.mapDevice.id, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    toast(value ? "Template assigned" : "Template cleared");
    await render();
  },
  async "decode-map"() {
    harvestRows();
    const preview = await api(`/api/devices/${state.mapDevice.id}/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ points: state.rows.map((row) => payloadFrom(row, state.mapDevice.id)) }),
    });
    const byKey = new Map(preview.rows.map((row) => [selectionKey(state.mapDevice.id, row), row]));
    state.rows = state.rows.map((row) => {
      const updated = byKey.get(selectionKey(state.mapDevice.id, row));
      if (!updated) return row;
      return { ...row, value: updated.value, quality: updated.quality, raw: updated.raw, error: updated.error };
    });
    const wrap = document.querySelector(".table-wrap:last-of-type");
    if (wrap) wrap.innerHTML = mapTable();
    else await render();
  },
  async "save-map-template"() {
    harvestRows();
    const device = state.mapDevice;
    const created = await api(`/api/devices/${device.id}/save-template`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: (device.product_code || device.label) + " labels",
        vendor: device.vendor || "",
        product_code: device.product_code || "",
        model: device.model || "",
        revision: device.revision || "",
        assign: true,
        points: state.rows.map((row) => payloadFrom(row, device.id)),
      }),
    });
    toast("Saved " + created.name);
    await render();
  },
  "toggle-row"(button) {
    const row = state.rows[Number(button.dataset.index)];
    const key = selectionKey(state.mapDevice.id, row);
    if (button.checked) state.selected.set(key, payloadFrom(row, state.mapDevice.id));
    else state.selected.delete(key);
  },
  "toggle-point"(button) {
    const point = state.points.find((row) => selectionKey(row.device_id, row) === button.dataset.key);
    if (!point) return;
    if (button.checked) state.selected.set(button.dataset.key, payloadFrom(point, point.device_id));
    else state.selected.delete(button.dataset.key);
    const count = document.querySelector(".top-actions .muted");
    if (count) count.textContent = `${state.selected.size} selected`;
  },
  "select-visible"() {
    for (const point of filteredPoints()) {
      state.selected.set(selectionKey(point.device_id, point), payloadFrom(point, point.device_id));
    }
    refreshPointTable();
  },
  "clear-selection"() {
    state.selected.clear();
    refreshPointTable();
  },
  async "save-profile"() {
    const name = document.getElementById("profile-name").value.trim() || "Point survey";
    const points = [...state.selected.values()];
    if (!points.length) throw new Error("Check at least one point");
    const profile = await api("/api/profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, points }),
    });
    toast("Saved " + profile.name);
    state.reportForm.title = profile.name;
    go("report/" + profile.id);
  },
  async "new-template"() {
    const created = await api("/api/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: "New template",
        points: [{ name: "New point", function: "holding", address: 0, data_type: "uint16" }],
      }),
    });
    go("template/" + created.id);
  },
  "add-template-row"() {
    harvestRows();
    state.rows.push({ name: "New point", function: "holding", address: 0, data_type: "uint16", word_order: "ABCD", scale: 1, offset: 0, units: "", bit: null, description: "" });
    const current = route();
    paintTemplates(current.id);
  },
  "delete-template-row"(button) {
    harvestRows();
    state.rows.splice(Number(button.dataset.index), 1);
    paintTemplates(route().id);
  },
  async "save-template"() {
    harvestRows();
    const id = state.template.id;
    await api("/api/templates/" + id, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: document.getElementById("tpl-name").value,
        vendor: document.getElementById("tpl-vendor").value,
        product_code: document.getElementById("tpl-product").value,
        model: document.getElementById("tpl-model").value,
        revision: state.template.revision || "",
        points: state.rows.map((row) => payloadFrom(row, 0)),
      }),
    });
    toast("Template saved");
    await render();
  },
  async "delete-template"(button) {
    if (!confirm("Delete this template?")) return;
    await api("/api/templates/" + button.dataset.id, { method: "DELETE" });
    go("templates");
  },
  async "read-profile"() {
    const id = state.profile && state.profile.id;
    if (!id) throw new Error("Choose a profile");
    state.profile = await api(`/api/profiles/${id}/read`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ timeout: 1, retries: 0, delay_ms: 15 }),
    });
    toast("Live read finished");
    await paintReport(id);
  },
  async "download-pdf"() {
    const id = state.profile && state.profile.id;
    if (!id) throw new Error("Choose a profile");
    await download(`/api/profiles/${id}/pdf`, reportBody(), "modbus-map.pdf");
  },
  async "download-csv"() {
    const id = state.profile && state.profile.id;
    if (!id) throw new Error("Choose a profile");
    await download(`/api/profiles/${id}/csv`, reportBody(), "modbus-map.csv");
  },
  async "upload-logo"() {
    const file = document.getElementById("logo-file").files[0];
    if (!file) throw new Error("Choose a PNG or JPEG first");
    const data = new FormData();
    data.append("file", file);
    await api("/api/logo", { method: "POST", body: data });
    toast("Logo saved");
  },
  async "delete-profile"(button) {
    if (!confirm("Delete this profile?")) return;
    await api("/api/profiles/" + button.dataset.id, { method: "DELETE" });
    state.reportForm.profileId = "";
    go("report");
  },
};

document.body.addEventListener("click", async (event) => {
  const nav = event.target.closest("[data-nav]");
  if (nav && nav.dataset.nav) {
    go(nav.dataset.nav);
    return;
  }
  const button = event.target.closest("[data-action]");
  if (!button || !actions[button.dataset.action]) return;
  if (button.dataset.action === "toggle-row" || button.dataset.action === "toggle-point") {
    actions[button.dataset.action](button);
    return;
  }
  try {
    await actions[button.dataset.action](button);
  } catch (error) {
    toast(error.message || String(error));
  }
});

async function runDirectSerial(mode) {
  const form = state.directForm;
  const job = await api("/api/direct/serial", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      kind: form.kind,
      serial_port: form.serial_port,
      mode,
      baud: Number(form.baud),
      parity: form.parity,
      stopbits: Number(form.stopbits),
      bytesize: Number(form.bytesize),
      framing: form.framing,
      rts_mode: form.rts_mode,
      echo_suppress: !!form.echo_suppress,
      unit_id: Number(form.unit_id) || 1,
      timeout: 0.2,
      delay_ms: 40,
    }),
  });
  state.job = job;
  paintJob();
  const finished = await watchJob(job.id);
  if (finished.status === "error") throw new Error(finished.error || "Direct connect failed");
  toast(finished.result?.count ? "Device saved. Scan and report it from the device list." : "No answer");
  if (finished.result?.count) go("devices");
}

document.body.addEventListener("change", (event) => {
  if (event.target.id === "direct-line") applyDirectLine(event.target.value);
  const bound = event.target.closest("[data-bind]");
  if (bound) {
    const [group, key] = bound.dataset.bind.split(".");
    state[group][key] = bound.type === "checkbox" ? bound.checked : (bound.type === "number" ? Number(bound.value) : bound.value);
  }
  const field = event.target.closest("[data-point-field]");
  if (field && state.rows[Number(field.dataset.index)]) {
    const index = Number(field.dataset.index);
    const key = field.dataset.pointField;
    state.rows[index][key] = field.type === "number" && field.value !== "" ? Number(field.value) : field.value;
  }
});

window.addEventListener("hashchange", () => { render(); });
if (!location.hash) location.hash = "overview";
render();
