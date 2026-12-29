/* Smart Media Archive Manager — Frontend SPA connected directly to live FastAPI backend */

const STATE = {
  view: "dashboard",
  drives: [],
  mediaTypes: [],
  scanTimer: null,
  lastOrganizerPreview: null,
  logTab: "activity",
};

const VIEW_TITLES = {
  dashboard: "داشبورد اصلی",
  drives: "مدیریت درایوها",
  search: "جست‌وجوی هوشمند چنداسمی",
  media: "نمایش آثار پیدا‌شده",
  scanner: "اسکن آرشیو",
  incoming: "مدیریت فایل‌های جدید",
  organizer: "مرتب‌سازی پوشه‌ها",
  aliases: "مدیریت نام‌های جایگزین",
  posters: "مدیریت پوسترها",
  episodes: "گزارش قسمت‌های ناقص",
  logs: "گزارش خطاها و فعالیت‌ها",
  settings: "تنظیمات و ماژول تلگرام",
};

const SCAN_STATUS_LABELS = {
  never_scanned: ["اسکن‌نشده", "badge"],
  scanning: ["در حال اسکن", "badge badge-info"],
  paused: ["متوقف موقت", "badge badge-warn"],
  completed: ["اسکن‌شده", "badge badge-ok"],
  failed: ["خطا در اسکن", "badge badge-danger"],
  cancelled: ["لغوشده", "badge badge-warn"],
};

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtBytes(bytes) {
  const n = Number(bytes || 0);
  if (n <= 0) return "۰ بایت";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(i >= 3 ? 2 : 1)} ${units[i]}`;
}

function fmtDate(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString("fa-IR");
  } catch {
    return iso;
  }
}

function mediaTypeLabel(key) {
  const found = STATE.mediaTypes.find((m) => m.key === key);
  return found ? found.label : key || "سایر";
}

function toast(msg, kind = "ok") {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(url, opts = {}) {
  const headers = opts.body instanceof FormData ? {} : { "Content-Type": "application/json" };
  const res = await fetch(url, { ...opts, headers: { ...headers, ...(opts.headers || {}) } });
  let data = {};
  try {
    data = await res.json();
  } catch {}
  if (!res.ok) {
    throw new Error(data.detail || data.message || `خطای ارتباط (${res.status})`);
  }
  return data;
}

function openModal(title, html) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = html;
  document.getElementById("modalBackdrop").classList.add("open");
}

function closeModal() {
  document.getElementById("modalBackdrop").classList.remove("open");
}

function switchView(view) {
  STATE.view = view;
  document.querySelectorAll(".view").forEach((s) => s.classList.remove("active"));
  document.getElementById(`view-${view}`)?.classList.add("active");
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === view);
  });
  document.getElementById("pageTitle").textContent = VIEW_TITLES[view] || view;
  document.getElementById("sidebar").classList.remove("open");

  if (view === "dashboard") loadDashboard();
  if (view === "drives") loadDrives();
  if (view === "search") populateSearchFilters();
  if (view === "media") loadMediaLibrary();
  if (view === "scanner") loadScannerView();
  if (view === "aliases") loadAliases();
  if (view === "posters") loadPostersView();
  if (view === "episodes") loadEpisodesOverview();
  if (view === "logs") loadLogsView();
  if (view === "settings") loadSettingsView();
}

async function openInExplorer(path) {
  try {
    const res = await api("/api/open-explorer", {
      method: "POST",
      body: JSON.stringify({ path }),
    });
    if (res.status === "unsupported_headless") {
      toast(`مسیر واقعی روی دیسک: ${res.path}`, "warn");
    } else {
      toast("پوشه در مرورگر فایل باز شد.");
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Dashboard --- */
async function loadDashboard() {
  try {
    const data = await api("/api/dashboard");
    STATE.drives = data.drives || [];
    STATE.mediaTypes = data.media_types || [];
    const s = data.stats;

    const badge = document.getElementById("safetyBadge");
    if (data.read_only_mode) {
      badge.textContent = "حالت فقط‌خواندنی فعال";
      badge.className = "safety-indicator";
    } else {
      badge.textContent = "حالت مرتب‌سازی با تأیید";
      badge.className = "safety-indicator rw";
    }

    document.getElementById("dashboardKpis").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">آثار ثبت‌شده</div><div class="kpi-value">${s.media_items}</div><div class="kpi-sub">حجم ایندکس‌شده: ${fmtBytes(s.total_size_bytes)}</div></div>
      <div class="kpi-card"><div class="kpi-label">تعداد فایل‌ها</div><div class="kpi-value">${s.total_files}</div><div class="kpi-sub">${s.total_folders} پوشه</div></div>
      <div class="kpi-card"><div class="kpi-label">درایوهای اسکن‌شده</div><div class="kpi-value">${s.scanned_drives} از ${s.total_drives}</div><div class="kpi-sub">${s.selected_drives} انتخاب‌شده · ${s.unscanned_drives} اسکن‌نشده</div></div>
      <div class="kpi-card"><div class="kpi-label">آخرین اسکن</div><div class="kpi-value" style="font-size:15px;padding-top:6px;">${s.last_scan_at ? fmtDate(s.last_scan_at) : "هنوز اسکن نشده"}</div><div class="kpi-sub">فایل جدید: ${s.new_files_last_scan} · خطا: ${s.error_count}</div></div>
      <div class="kpi-card"><div class="kpi-label">فایل‌های تکراری</div><div class="kpi-value">${s.duplicate_files}</div><div class="kpi-sub">نیازمند بررسی</div></div>
      <div class="kpi-card"><div class="kpi-label">آثار دارای افتادگی</div><div class="kpi-value">${s.missing_episodes_items}</div><div class="kpi-sub">قسمت یا چپتر گم‌شده</div></div>
      <div class="kpi-card"><div class="kpi-label">نام‌های جایگزین (Alias)</div><div class="kpi-value">${s.alias_count}</div><div class="kpi-sub">فارسی، انگلیسی، لاتین</div></div>
      <div class="kpi-card"><div class="kpi-label">وضعیت عملیات جاری</div><div class="kpi-value" style="font-size:17px;padding-top:4px;">${data.scan.is_running ? "در حال اسکن" : data.scan.status === "paused" ? "متوقف موقت" : "آماده"}</div><div class="kpi-sub">${esc(data.scan.drive_label || "—")}</div></div>
    `;

    updateScanBanner(data.scan);

    if (!STATE.drives.length) {
      document.getElementById("dashboardDrivesTable").innerHTML = `<div class="empty-state">درایوی یافت نشد.</div>`;
    } else {
      document.getElementById("dashboardDrivesTable").innerHTML = `
        <table>
          <thead><tr><th>درایو</th><th>انتخاب</th><th>وضعیت</th><th>فایل‌ها</th></tr></thead>
          <tbody>
            ${STATE.drives.map((d) => {
              const [lbl, cls] = SCAN_STATUS_LABELS[d.scan_status] || [d.scan_status, "badge"];
              return `<tr>
                <td><strong>${esc(d.label)}</strong><div class="path-cell">${esc(d.path)}</div></td>
                <td>${d.is_selected ? '<span class="badge badge-warn">انتخاب‌شده</span>' : '<span class="badge">خارج</span>'}</td>
                <td><span class="${cls}">${lbl}</span></td>
                <td>${d.total_files}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      `;
    }

    const logs = data.recent_logs || [];
    document.getElementById("dashboardRecentLogs").innerHTML = logs.length
      ? logs.slice(0, 6).map((l) => `
          <div style="display:flex;justify-content:space-between;gap:10px;padding:7px 0;border-bottom:1px solid var(--border);font-size:12.5px;">
            <span><span class="badge ${l.level === "error" ? "badge-danger" : l.level === "action" ? "badge-ok" : ""}" style="margin-left:6px;">${esc(l.category)}</span>${esc(l.message)}</span>
            <span style="color:var(--text-faint);white-space:nowrap;">${fmtDate(l.created_at)}</span>
          </div>`).join("")
      : `<div class="empty-state">هنوز فعالیتی ثبت نشده است.</div>`;
  } catch (e) {
    toast(e.message, "err");
  }
}

function updateScanBanner(scan) {
  const banner = document.getElementById("dashboardScanBanner");
  if (scan && scan.is_running) {
    banner.style.display = "block";
    document.getElementById("liveScanText").textContent =
      `درایو ${scan.drive_label} — ${scan.processed_dirs} پوشه و ${scan.processed_files} فایل بررسی شده | مسیر: ${scan.current_dir || "..."}`;
    if (!STATE.scanTimer) {
      STATE.scanTimer = setInterval(pollScanStatus, 1800);
    }
  } else {
    banner.style.display = "none";
    if (STATE.scanTimer) {
      clearInterval(STATE.scanTimer);
      STATE.scanTimer = null;
    }
  }
}

async function pollScanStatus() {
  try {
    const s = await api("/api/scan/status");
    updateScanBanner(s);
    if (STATE.view === "scanner") renderScannerState(s);
    if (!s.is_running && STATE.view === "dashboard") loadDashboard();
    if (!s.is_running && STATE.view === "drives") loadDrives();
  } catch {}
}

/* --- Drives --- */
async function loadDrives() {
  try {
    const data = await api("/api/drives");
    STATE.drives = data.drives || [];
    const wrap = document.getElementById("drivesTableWrap");
    if (!STATE.drives.length) {
      wrap.innerHTML = `<div class="empty-state">هیچ درایوی شناسایی نشد.</div>`;
      return;
    }
    wrap.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>انتخاب</th>
            <th>درایو / مسیر</th>
            <th>فضای کل / آزاد</th>
            <th>وضعیت اسکن</th>
            <th>آمار ایندکس</th>
            <th>عملیات</th>
          </tr>
        </thead>
        <tbody>
          ${STATE.drives.map((d) => {
            const [lbl, cls] = SCAN_STATUS_LABELS[d.scan_status] || [d.scan_status, "badge"];
            return `<tr>
              <td>
                <input type="checkbox" class="drive-sel-cb" data-id="${d.id}" ${d.is_selected ? "checked" : ""} style="width:17px;height:17px;cursor:pointer;">
              </td>
              <td>
                <strong>${esc(d.display_name || d.label)}</strong>
                ${d.is_custom ? '<span class="badge badge-info" style="margin-right:6px;">سفارشی</span>' : ""}
                <div class="path-cell">${esc(d.path)}</div>
              </td>
              <td>${d.total_bytes ? `${fmtBytes(d.total_bytes)} <div style="font-size:11px;color:var(--text-faint);">آزاد: ${fmtBytes(d.free_bytes)}</div>` : "—"}</td>
              <td>
                <span class="${cls}">${lbl}</span>
                <div style="font-size:11px;color:var(--text-faint);margin-top:3px;">${d.last_scan_at ? fmtDate(d.last_scan_at) : "هرگز اسکن نشده"}</div>
              </td>
              <td>${d.total_files} فایل<div style="font-size:11px;color:var(--text-faint);">${d.total_folders} پوشه · ${d.total_media_items} اثر</div></td>
              <td>
                <div class="btn-row">
                  <button class="btn btn-sm btn-primary drive-scan-one" data-id="${d.id}" ${!d.is_selected ? "disabled title='ابتدا این درایو را انتخاب کنید'" : ""}>اسکن</button>
                  <button class="btn btn-sm drive-report-btn" data-id="${d.id}">گزارش</button>
                  ${d.is_custom ? `<button class="btn btn-sm btn-danger drive-del-btn" data-id="${d.id}">حذف</button>` : ""}
                </div>
              </td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
    `;

    wrap.querySelectorAll(".drive-sel-cb").forEach((cb) => {
      cb.addEventListener("change", async () => {
        try {
          await api(`/api/drives/${cb.dataset.id}/select`, {
            method: "PATCH",
            body: JSON.stringify({ selected: cb.checked }),
          });
          toast(cb.checked ? "درایو انتخاب شد." : "درایو از فهرست انتخاب خارج شد.");
          loadDrives();
        } catch (e) {
          toast(e.message, "err");
        }
      });
    });

    wrap.querySelectorAll(".drive-scan-one").forEach((btn) => {
      btn.addEventListener("click", () => startScan([Number(btn.dataset.id)]));
    });

    wrap.querySelectorAll(".drive-report-btn").forEach((btn) => {
      btn.addEventListener("click", () => showDriveReport(Number(btn.dataset.id)));
    });

    wrap.querySelectorAll(".drive-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/drives/${btn.dataset.id}`, { method: "DELETE" });
          toast("مسیر سفارشی حذف شد.");
          loadDrives();
        } catch (e) {
          toast(e.message, "err");
        }
      });
    });
  } catch (e) {
    toast(e.message, "err");
  }
}

async function startScan(driveIds = [], scanType = "incremental") {
  try {
    await api("/api/scan/start", {
      method: "POST",
      body: JSON.stringify({ drive_ids: driveIds, scan_type: scanType }),
    });
    toast("اسکن درایوهای انتخاب‌شده آغاز شد.");
    pollScanStatus();
    if (STATE.view === "drives") loadDrives();
    if (STATE.view === "scanner") loadScannerView();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function showDriveReport(driveId) {
  try {
    const r = await api(`/api/drives/${driveId}/report`);
    const d = r.drive;
    openModal(
      `گزارش درایو ${d.display_name || d.label}`,
      `
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:14px;">
        <div class="kpi-card"><div class="kpi-label">فایل‌ها</div><div class="kpi-value">${d.total_files}</div></div>
        <div class="kpi-card"><div class="kpi-label">حجم ایندکس‌شده</div><div class="kpi-value" style="font-size:17px;">${fmtBytes(r.total_indexed_bytes)}</div></div>
        <div class="kpi-card"><div class="kpi-label">تکراری‌ها</div><div class="kpi-value">${r.duplicate_files}</div></div>
      </div>
      <div class="path-cell" style="max-width:none;margin-bottom:12px;">مسیر: ${esc(d.path)}</div>
      <h4>پرتکرارترین پسوندها</h4>
      <table><thead><tr><th>پسوند</th><th>تعداد</th><th>حجم</th></tr></thead><tbody>
      ${(r.extensions || []).map((e) => `<tr><td class="ltr">${esc(e.extension || "(بدون پسوند)")}</td><td>${e.count}</td><td>${fmtBytes(e.total_bytes)}</td></tr>`).join("") || '<tr><td colspan="3">هنوز اسکن نشده است.</td></tr>'}
      </tbody></table>
      <h4 style="margin-top:14px;">خطاهای اخیر (${(r.recent_errors || []).length})</h4>
      ${(r.recent_errors || []).slice(0, 8).map((er) => `<div class="alert alert-danger" style="margin-bottom:6px;">${esc(er.path)}: ${esc(er.message)}</div>`).join("") || '<p style="color:var(--text-muted);font-size:12.5px;">خطایی ثبت نشده است.</p>'}
      `
    );
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Smart Search --- */
async function populateSearchFilters() {
  try {
    const [dash, drv] = await Promise.all([api("/api/dashboard"), api("/api/drives")]);
    STATE.mediaTypes = dash.media_types || [];
    STATE.drives = drv.drives || [];
    const typeSel = document.getElementById("searchMediaType");
    const mediaFilterSel = document.getElementById("mediaFilterType");
    const typeOpts = '<option value="">همه</option>' + STATE.mediaTypes.map((m) => `<option value="${m.key}">${esc(m.label)}</option>`).join("");
    typeSel.innerHTML = typeOpts;
    if (mediaFilterSel) mediaFilterSel.innerHTML = typeOpts;

    const drvSel = document.getElementById("searchDriveFilter");
    drvSel.innerHTML = '<option value="">همه درایوهای اسکن‌شده</option>' + STATE.drives.map((d) => `<option value="${d.id}">${esc(d.label)} (${esc(d.path)})</option>`).join("");
  } catch {}
}

async function runSearch(queryOverride = null) {
  const input = document.getElementById("searchQueryInput");
  if (queryOverride !== null) input.value = queryOverride;
  const q = input.value.trim();
  const mediaType = document.getElementById("searchMediaType").value;
  const driveId = document.getElementById("searchDriveFilter").value;
  const statusEl = document.getElementById("searchStatusBanner");
  const termsEl = document.getElementById("searchExpandedTerms");
  const resEl = document.getElementById("searchResultsContainer");

  try {
    const params = new URLSearchParams({ q });
    if (mediaType) params.set("media_type", mediaType);
    if (driveId) params.set("drive_id", driveId);
    const data = await api(`/api/search?${params.toString()}`);

    const alertCls = data.total_results > 0 ? "alert-ok" : data.unscanned_drives?.length ? "alert-warn" : "alert-danger";
    statusEl.innerHTML = `<div class="alert ${alertCls}">${esc(data.message)}</div>`;

    if (data.expanded_terms?.length > 1) {
      termsEl.innerHTML = `<div class="chip-row" style="margin-bottom:14px;">
        <span style="font-size:12px;color:var(--text-muted);align-self:center;">نام‌های بررسی‌شده:</span>
        ${data.expanded_terms.map((t) => `<span class="badge badge-info">${esc(t)}</span>`).join("")}
      </div>`;
    } else {
      termsEl.innerHTML = "";
    }

    if (!data.results?.length) {
      resEl.innerHTML = "";
      return;
    }

    resEl.innerHTML = data.results.map((r) => `
      <div class="search-result">
        <div class="sr-poster">
          ${r.poster_path ? `<img src="/api/media/${r.id}/poster-image" alt="${esc(r.title_en || r.title_fa)}" onerror="this.remove();">` : "بدون پوستر"}
        </div>
        <div class="sr-body">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;">
            <div>
              <strong style="font-size:15px;">${esc(r.title_en || r.title_fa)}</strong>
              ${r.title_fa && r.title_en ? `<span style="color:var(--text-muted);margin-right:8px;">— ${esc(r.title_fa)}</span>` : ""}
              ${r.year ? `<span class="badge" style="margin-right:6px;">${r.year}</span>` : ""}
            </div>
            <div class="btn-row">
              <span class="badge badge-warn">امتیاز تطابق: ${r.score}</span>
              <span class="badge">${esc(mediaTypeLabel(r.media_type))}</span>
              <button class="btn btn-sm sr-detail-btn" data-id="${r.id}">جزئیات و قسمت‌ها</button>
            </div>
          </div>
          <div class="chip-row" style="margin-top:7px;">
            <span class="badge">${r.file_count} فایل</span>
            <span class="badge">${r.episode_count} قسمت/چپتر</span>
            ${r.seasons?.length ? `<span class="badge">فصل‌ها: ${r.seasons.join("، ")}</span>` : ""}
            ${r.qualities?.length ? `<span class="badge badge-info">${r.qualities.join(" / ")}</span>` : ""}
            ${r.completeness_status === "incomplete" ? `<span class="badge badge-danger">احتمال افتادگی</span>` : ""}
            ${r.has_duplicates ? `<span class="badge badge-warn">دارای تکراری</span>` : ""}
          </div>
          <div style="font-size:11.5px;color:var(--text-faint);margin-top:6px;">
            پیدا‌شده از طریق: <code>${esc(r.matched_via)}</code> (کلید: ${esc(r.matched_term)})
          </div>
          ${r.locations.map((loc) => `
            <div class="sr-location">
              <div style="min-width:0;flex:1;">
                <span class="badge badge-ok" style="margin-left:6px;">درایو ${esc(loc.drive_label)}</span>
                <span style="font-size:12px;color:var(--text-muted);">${loc.file_count} فایل</span>
                <div class="path-cell" style="max-width:none;margin-top:3px;">${esc(loc.folder_path)}</div>
              </div>
              <button class="btn btn-sm btn-primary open-exp-btn" data-path="${esc(loc.folder_path)}">بازکردن محل فایل در ویندوز</button>
            </div>
          `).join("")}
        </div>
      </div>
    `).join("");

    resEl.querySelectorAll(".open-exp-btn").forEach((b) => b.addEventListener("click", () => openInExplorer(b.dataset.path)));
    resEl.querySelectorAll(".sr-detail-btn").forEach((b) => b.addEventListener("click", () => showMediaDetailModal(Number(b.dataset.id))));
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Media Library & Detail Modal --- */
async function loadMediaLibrary() {
  await populateSearchFilters();
  const type = document.getElementById("mediaFilterType").value;
  const comp = document.getElementById("mediaFilterCompleteness").value;
  const params = new URLSearchParams();
  if (type) params.set("media_type", type);
  if (comp) params.set("completeness", comp);

  try {
    const data = await api(`/api/media?${params.toString()}`);
    const grid = document.getElementById("mediaGrid");
    if (!data.items?.length) {
      grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">هنوز اثری یافت نشد. از بخش مدیریت درایوها یک درایو را اسکن کنید.</div>`;
      return;
    }
    grid.innerHTML = data.items.map((m) => `
      <div class="media-card">
        <div class="poster-box">
          ${m.poster_path ? `<img src="/api/media/${m.id}/poster-image" alt="${esc(m.title_en || m.title_fa)}" onerror="this.remove();">` : `<div>${esc(m.title_en || m.title_fa)}<br><span style="font-size:10.5px;">بدون پوستر</span></div>`}
        </div>
        <div class="media-body">
          <div class="media-title">${esc(m.title_en || m.title_fa)}</div>
          <div class="media-sub">${esc(m.title_fa && m.title_en ? m.title_fa : mediaTypeLabel(m.media_type))}</div>
          <div class="media-meta">
            ${m.year ? `<span class="badge">${m.year}</span>` : ""}
            <span class="badge">${m.file_count} فایل</span>
            ${m.drive_label ? `<span class="badge badge-ok">${esc(m.drive_label)}</span>` : ""}
            ${m.completeness_status === "incomplete" ? `<span class="badge badge-danger">ناقص</span>` : ""}
            ${m.has_duplicates ? `<span class="badge badge-warn">تکراری</span>` : ""}
          </div>
          <button class="btn btn-sm" style="margin-top:8px;" data-open-media="${m.id}">جزئیات، ویرایش و قسمت‌ها</button>
        </div>
      </div>
    `).join("");
    grid.querySelectorAll("[data-open-media]").forEach((b) => {
      b.addEventListener("click", () => showMediaDetailModal(Number(b.dataset.openMedia)));
    });
  } catch (e) {
    toast(e.message, "err");
  }
}

async function showMediaDetailModal(mediaId) {
  try {
    const [detail, ep] = await Promise.all([
      api(`/api/media/${mediaId}`),
      api(`/api/media/${mediaId}/episodes`),
    ]);
    const item = detail.item;
    const html = `
      <div class="form-row" style="margin-bottom:14px;">
        <div class="field"><label>نام انگلیسی</label><input type="text" id="editEn" value="${esc(item.title_en)}"></div>
        <div class="field"><label>نام فارسی</label><input type="text" id="editFa" value="${esc(item.title_fa)}"></div>
        <div class="field" style="max-width:110px;"><label>سال</label><input type="number" id="editYear" value="${item.year || ""}"></div>
        <button class="btn btn-primary" id="saveMediaEditBtn">ذخیره و یادگیری نام</button>
      </div>
      <div class="chip-row" style="margin-bottom:12px;">
        <span class="badge">${esc(mediaTypeLabel(item.media_type))}</span>
        <span class="badge">${ep.total_files} فایل</span>
        ${ep.qualities.length ? `<span class="badge badge-info">${ep.qualities.join(" / ")}</span>` : ""}
        ${item.primary_folder_path ? `<button class="btn btn-sm" id="modalOpenExpBtn">بازکردن پوشه در ویندوز</button>` : ""}
      </div>
      ${ep.seasons.map((s) => `
        <div class="alert ${s.is_complete_so_far ? "alert-ok" : "alert-warn"}" style="margin-bottom:8px;">
          <strong>فصل ${s.season}:</strong> موجود: ${s.present_ranges.join("، ") || "—"} (${s.present_count} قسمت)
          ${s.missing_ranges.length ? `<br>احتمالاً گم‌شده: <strong>${s.missing_ranges.join("، ")}</strong>` : ""}
          ${s.duplicate_episodes.length ? `<br>تکراری: ${s.duplicate_episodes.map((d) => `E${d.episode} (${d.qualities.join("/")})`).join("، ")}` : ""}
        </div>
      `).join("")}
      ${ep.chapters ? `
        <div class="alert ${ep.chapters.missing_chapters.length ? "alert-warn" : "alert-ok"}">
          <strong>چپترهای مانهوا/مانگا:</strong> موجود: ${ep.chapters.present_ranges.join("، ")} (بالاترین: ${ep.chapters.highest_chapter})
          ${ep.chapters.missing_ranges.length ? `<br>چپترهای ناقص: <strong>${ep.chapters.missing_ranges.join("، ")}</strong>` : ""}
        </div>
      ` : ""}
      <h4>فایل‌های ثبت‌شده</h4>
      <div class="table-wrap" style="max-height:240px;overflow-y:auto;">
        <table>
          <thead><tr><th>نام فایل</th><th>فصل/قسمت</th><th>کیفیت</th><th>حجم</th></tr></thead>
          <tbody>
            ${detail.files.map((f) => `
              <tr>
                <td class="ltr" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(f.path)}">${esc(f.filename)}</td>
                <td>${f.parsed_chapter ? `Ch ${f.parsed_chapter}` : f.parsed_episode ? `S${f.parsed_season || 1}E${f.parsed_episode}` : "—"}</td>
                <td>${esc(f.parsed_quality || "—")}</td>
                <td>${fmtBytes(f.size_bytes)}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    `;
    openModal(item.title_en || item.title_fa || "جزئیات اثر", html);

    document.getElementById("saveMediaEditBtn").addEventListener("click", async () => {
      try {
        await api(`/api/media/${mediaId}`, {
          method: "PATCH",
          body: JSON.stringify({
            title_en: document.getElementById("editEn").value.trim(),
            title_fa: document.getElementById("editFa").value.trim(),
            year: Number(document.getElementById("editYear").value) || null,
            learn_aliases: true,
          }),
        });
        toast("اطلاعات اثر ذخیره و نام جدید در سیستم آلیاس یاد گرفته شد.");
        closeModal();
        if (STATE.view === "media") loadMediaLibrary();
      } catch (e) {
        toast(e.message, "err");
      }
    });
    document.getElementById("modalOpenExpBtn")?.addEventListener("click", () => openInExplorer(item.primary_folder_path));
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Scanner View --- */
async function loadScannerView() {
  try {
    const s = await api("/api/scan/status");
    renderScannerState(s);
    if (s.is_running && !STATE.scanTimer) {
      STATE.scanTimer = setInterval(pollScanStatus, 1800);
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderScannerState(s) {
  const box = document.getElementById("scannerLiveBox");
  box.innerHTML = s.is_running
    ? `<div class="alert alert-ok">در حال اسکن درایو <strong>${esc(s.drive_label)}</strong> — ${s.processed_dirs} پوشه | ${s.processed_files} فایل | جدید: ${s.new_files} | خطا: ${s.error_count}<div class="path-cell" style="max-width:none;margin-top:4px;">${esc(s.current_dir)}</div></div><div class="progress-track"><div class="progress-fill indeterminate"></div></div>`
    : `<div class="alert">وضعیت فعلی: <strong>${s.status === "paused" ? "متوقف موقت (قابل ادامه)" : s.status === "cancelled" ? "لغو‌شده" : "آماده شروع"}</strong></div>`;

  const rows = s.recent_sessions || [];
  document.getElementById("scanSessionsTable").innerHTML = rows.length
    ? `<table>
        <thead><tr><th>درایو</th><th>نوع</th><th>وضعیت</th><th>بررسی / جدید / تغییر / حذف / تغییرنام</th><th>خطا</th><th>عملیات</th></tr></thead>
        <tbody>
          ${rows.map((r) => `
            <tr>
              <td><strong>${esc(r.drive_label)}</strong></td>
              <td>${r.scan_type === "full" ? "کامل" : "افزایشی"}</td>
              <td><span class="badge ${r.status === "completed" ? "badge-ok" : r.status === "paused" ? "badge-warn" : r.status === "failed" ? "badge-danger" : "badge-info"}">${esc(r.status)}</span></td>
              <td>${r.processed_files} / ${r.new_files} / ${r.updated_files} / ${r.deleted_files} / ${r.renamed_files}</td>
              <td>${r.error_count}</td>
              <td>${r.status === "paused" ? `<button class="btn btn-sm btn-primary resume-sess-btn" data-id="${r.id}">ادامه اسکن</button>` : "—"}</td>
            </tr>`).join("")}
        </tbody>
      </table>`
    : `<div class="empty-state">هنوز هیچ اسکن ثبت نشده است.</div>`;

  document.querySelectorAll(".resume-sess-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await api(`/api/scan/resume/${b.dataset.id}`, { method: "POST" });
        toast("ادامه اسکن از وضعیت ذخیره‌شده آغاز شد.");
        loadScannerView();
      } catch (e) {
        toast(e.message, "err");
      }
    });
  });
}

/* --- Incoming & Organizer --- */
async function runIncomingPreview() {
  const inc = document.getElementById("incomingFolderInput").value.trim();
  const root = document.getElementById("incomingTargetRoot").value.trim();
  if (!inc) {
    toast("لطفاً مسیر پوشه فایل‌های جدید (Downloads) را وارد کنید.", "warn");
    return;
  }
  try {
    const data = await api("/api/organizer/preview", {
      method: "POST",
      body: JSON.stringify({ incoming_folder: inc, target_root_folder: root }),
    });
    STATE.lastOrganizerPreview = data;
    const sum = data.summary;
    document.getElementById("incomingSummary").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">کل فایل‌های جدید</div><div class="kpi-value">${sum.total}</div></div>
        <div class="kpi-card"><div class="kpi-label">انتقال به پوشه موجود</div><div class="kpi-value" style="color:var(--success);">${sum.move_to_existing}</div></div>
        <div class="kpi-card"><div class="kpi-label">ساخت پوشه جدید</div><div class="kpi-value" style="color:var(--info);">${sum.create_new_folder}</div></div>
        <div class="kpi-card"><div class="kpi-label">تکراری / نیازمند بررسی</div><div class="kpi-value" style="color:var(--accent);">${sum.skip_duplicate + sum.needs_review}</div></div>
      </div>
    `;
    document.getElementById("incomingPreviewPanel").style.display = "block";
    document.getElementById("incomingTable").innerHTML = renderOrganizerRows(data.items, false);
    document.getElementById("organizerTableWrap").innerHTML = renderOrganizerRows(data.items, true);
    document.getElementById("orgApplyBtn").disabled = !data.items.some((x) => x.action === "move_to_existing" || x.action === "create_new_folder");
    toast("پیش‌نمایش فایل‌های جدید آماده شد (هیچ فایلی جابه‌جا نشد).");
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderOrganizerRows(items, selectable) {
  if (!items.length) return `<div class="empty-state">فایل رسانه‌ای جدیدی در این پوشه پیدا نشد.</div>`;
  const actionMap = {
    move_to_existing: ["پوشه موجود", "badge badge-ok"],
    create_new_folder: ["پوشه جدید", "badge badge-info"],
    skip_duplicate: ["تکراری (رد شود)", "badge badge-warn"],
    needs_review: ["نیاز به بررسی دستی", "badge badge-danger"],
  };
  return `
    <table>
      <thead>
        <tr>
          ${selectable ? "<th>تأیید</th>" : ""}
          <th>فایل فعلی</th>
          <th>اقدام پیشنهادی</th>
          <th>مقصد پیشنهادی</th>
          <th>دلیل انتخاب</th>
        </tr>
      </thead>
      <tbody>
        ${items.map((it, idx) => {
          const [al, ac] = actionMap[it.action] || [it.action, "badge"];
          const allowed = it.action === "move_to_existing" || it.action === "create_new_folder";
          return `<tr>
            ${selectable ? `<td><input type="checkbox" class="org-item-cb" data-idx="${idx}" ${allowed ? "checked" : "disabled"} style="width:17px;height:17px;"></td>` : ""}
            <td><strong>${esc(it.filename)}</strong><div class="path-cell">${esc(it.source_path)}</div></td>
            <td><span class="${ac}">${al}</span></td>
            <td><div class="path-cell" style="max-width:340px;">${esc(it.proposed_dest)}</div></td>
            <td style="font-size:12px;color:var(--text-muted);">${esc(it.reason)}</td>
          </tr>`;
        }).join("")}
      </tbody>
    </table>
  `;
}

/* --- Aliases --- */
async function loadAliases() {
  const q = document.getElementById("aliasSearchInput").value.trim();
  try {
    const data = await api(`/api/aliases?q=${encodeURIComponent(q)}`);
    const groups = data.groups || [];
    document.getElementById("aliasesListWrap").innerHTML = groups.length
      ? groups.map((g) => `
          <div style="padding:12px 0;border-bottom:1px solid var(--border);">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:7px;">
              <strong>${esc(g.media_title_en || g.group_key)} ${g.media_title_fa ? `— ${esc(g.media_title_fa)}` : ""}</strong>
              <span class="badge">${g.aliases.length} نام</span>
            </div>
            <div class="chip-row" style="margin-top:0;">
              ${g.aliases.map((a) => `
                <span class="badge ${a.source === "builtin" ? "badge-info" : a.source === "user" ? "badge-ok" : ""}" style="gap:6px;">
                  ${esc(a.text)}
                  <button data-del-alias="${a.id}" style="border:0;background:transparent;color:inherit;cursor:pointer;padding:0;font-weight:800;" title="حذف">×</button>
                </span>
              `).join("")}
            </div>
          </div>
        `).join("")
      : `<div class="empty-state">گروهی پیدا نشد.</div>`;

    document.querySelectorAll("[data-del-alias]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          await api(`/api/aliases/${b.dataset.delAlias}`, { method: "DELETE" });
          toast("نام جایگزین حذف شد.");
          loadAliases();
        } catch (e) {
          toast(e.message, "err");
        }
      });
    });
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Posters --- */
async function loadPostersView() {
  const missingOnly = document.getElementById("posterMissingOnly").checked;
  try {
    const data = await api(`/api/media?missing_poster=${missingOnly}`);
    const grid = document.getElementById("postersMediaGrid");
    if (!data.items?.length) {
      grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">موردی برای مدیریت پوستر در این فیلتر نیست.</div>`;
      return;
    }
    grid.innerHTML = data.items.map((m) => `
      <div class="media-card">
        <div class="poster-box">
          ${m.poster_path ? `<img src="/api/media/${m.id}/poster-image" alt="${esc(m.title_en || m.title_fa)}">` : "بدون پوستر"}
        </div>
        <div class="media-body">
          <div class="media-title">${esc(m.title_en || m.title_fa)}</div>
          <div class="media-sub">${esc(m.title_fa || "")}</div>
          <div class="btn-row" style="margin-top:auto;padding-top:8px;">
            <button class="btn btn-sm btn-primary poster-find-btn" data-id="${m.id}" data-en="${esc(m.title_en)}" data-fa="${esc(m.title_fa)}" data-type="${esc(m.media_type)}" data-year="${m.year || ""}">جست‌وجوی آنلاین</button>
            <label class="btn btn-sm" style="cursor:pointer;">آپلود دستی<input type="file" accept="image/*" class="poster-upload-input" data-id="${m.id}" hidden></label>
          </div>
        </div>
      </div>
    `).join("");

    grid.querySelectorAll(".poster-find-btn").forEach((b) => {
      b.addEventListener("click", () => searchOnlinePosterModal(Number(b.dataset.id), b.dataset.en, b.dataset.fa, b.dataset.type, b.dataset.year ? Number(b.dataset.year) : null));
    });
    grid.querySelectorAll(".poster-upload-input").forEach((inp) => {
      inp.addEventListener("change", async () => {
        if (!inp.files?.length) return;
        const fd = new FormData();
        fd.append("file", inp.files[0]);
        try {
          await api(`/api/posters/upload/${inp.dataset.id}`, { method: "POST", body: fd });
          toast("پوستر دستی ذخیره شد.");
          loadPostersView();
        } catch (e) {
          toast(e.message, "err");
        }
      });
    });
  } catch (e) {
    toast(e.message, "err");
  }
}

async function searchOnlinePosterModal(mediaId, en, fa, type, year) {
  openModal("جست‌وجوی آنلاین پوستر", `<div class="empty-state">در حال جست‌وجو در AniList / Kitsu / Open Library / TMDB...</div>`);
  try {
    const res = await api("/api/posters/search", {
      method: "POST",
      body: JSON.stringify({ title_en: en, title_fa: fa, media_type: type, year }),
    });
    const html = `
      <div class="alert">${esc(res.message)}</div>
      <div class="poster-candidates">
        ${(res.candidates || []).map((c, i) => `
          <div class="poster-cand">
            <img src="${esc(c.poster_url)}" alt="${esc(c.title)}">
            <div class="poster-cand-body">
              <strong>${esc(c.title)}</strong>
              <span style="color:var(--text-muted);">${esc(c.provider)} · ${c.year || "—"}</span>
              <span class="badge badge-warn">تطابق ${c.confidence}</span>
              <button class="btn btn-sm btn-primary pick-poster-btn" data-idx="${i}" style="margin-top:auto;">تأیید و ذخیره پوستر</button>
            </div>
          </div>
        `).join("")}
      </div>
    `;
    document.getElementById("modalBody").innerHTML = html;
    document.querySelectorAll(".pick-poster-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const c = res.candidates[Number(b.dataset.idx)];
        try {
          await api("/api/posters/attach", {
            method: "POST",
            body: JSON.stringify({
              media_item_id: mediaId,
              poster_url: c.poster_url,
              provider: c.provider,
              external_id: c.external_id,
              overview: c.overview || "",
            }),
          });
          toast("پوستر تأییدشده ذخیره شد.");
          closeModal();
          loadPostersView();
        } catch (e) {
          toast(e.message, "err");
        }
      });
    });
  } catch (e) {
    document.getElementById("modalBody").innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`;
  }
}

/* --- Episodes Report --- */
async function loadEpisodesOverview() {
  const onlyIssues = document.getElementById("episodesIssuesOnly").checked;
  try {
    const data = await api(`/api/episodes/overview?only_issues=${onlyIssues}`);
    const reports = data.reports || [];
    const wrap = document.getElementById("episodesReportWrap");
    if (!reports.length) {
      wrap.innerHTML = `<div class="empty-state">موردی یافت نشد.</div>`;
      return;
    }
    wrap.innerHTML = reports.map((r) => `
      <div class="alert ${r.total_missing_episodes || (r.chapters && r.chapters.missing_chapters.length) ? "alert-warn" : ""}" style="margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
          <strong>${esc(r.media_item.title_en || r.media_item.title_fa)} ${r.media_item.title_fa && r.media_item.title_en ? `— ${esc(r.media_item.title_fa)}` : ""}</strong>
          <div class="btn-row">
            <span class="badge">${r.total_files} فایل</span>
            ${r.is_split_across_folders ? '<span class="badge badge-info">پخش‌شده در چند پوشه</span>' : ""}
            ${r.total_duplicate_episodes ? `<span class="badge badge-warn">${r.total_duplicate_episodes} قسمت تکراری</span>` : ""}
            ${r.total_missing_episodes ? `<span class="badge badge-danger">${r.total_missing_episodes} قسمت گم‌شده</span>` : ""}
          </div>
        </div>
        ${r.seasons.map((s) => `
          <div style="font-size:12px;margin-top:6px;">
            فصل ${s.season}: موجود <code>${s.present_ranges.join(", ")}</code>
            ${s.missing_ranges.length ? ` | ناقص: <strong style="color:var(--danger);">${s.missing_ranges.join(", ")}</strong>` : " | کامل تا آخرین قسمت"}
          </div>`).join("")}
        ${r.chapters ? `
          <div style="font-size:12px;margin-top:6px;">
            چپترهای مانهوا/مانگا (${r.chapters.archive_files_count} فایل آرشیو): موجود <code>${r.chapters.present_ranges.join(", ")}</code>
            ${r.chapters.missing_ranges.length ? ` | ناقص: <strong style="color:var(--danger);">${r.chapters.missing_ranges.join(", ")}</strong>` : ""}
          </div>` : ""}
      </div>
    `).join("");
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Logs & Errors --- */
async function loadLogsView() {
  const wrap = document.getElementById("logsTabContent");
  try {
    if (STATE.logTab === "activity") {
      const data = await api("/api/logs?limit=120");
      wrap.innerHTML = data.logs.length
        ? `<table><thead><tr><th>زمان</th><th>دسته</th><th>پیام</th></tr></thead><tbody>
          ${data.logs.map((l) => `<tr><td style="white-space:nowrap;">${fmtDate(l.created_at)}</td><td><span class="badge ${l.level === "error" ? "badge-danger" : l.level === "action" ? "badge-ok" : ""}">${esc(l.category)}</span></td><td>${esc(l.message)}</td></tr>`).join("")}
          </tbody></table>`
        : `<div class="empty-state">فعالیتی ثبت نشده است.</div>`;
    } else {
      const data = await api("/api/errors?limit=120");
      wrap.innerHTML = data.errors.length
        ? `<table><thead><tr><th>زمان</th><th>درایو</th><th>مسیر</th><th>خطا</th></tr></thead><tbody>
          ${data.errors.map((er) => `<tr><td style="white-space:nowrap;">${fmtDate(er.created_at)}</td><td>${esc(er.drive_label || "—")}</td><td class="path-cell">${esc(er.path)}</td><td style="color:var(--danger);">${esc(er.message)}</td></tr>`).join("")}
          </tbody></table>`
        : `<div class="empty-state">هیچ خطای اسکنی ثبت نشده است.</div>`;
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Settings & Telegram --- */
async function loadSettingsView() {
  try {
    const [sData, tData] = await Promise.all([api("/api/settings"), api("/api/telegram/status")]);
    const st = sData.settings || {};
    ["folder_template", "poster_filename", "incoming_folder", "tmdb_api_key", "fuzzy_threshold", "preferred_quality"].forEach((k) => {
      const el = document.getElementById(`set-${k}`);
      if (el) el.value = st[k] ?? "";
    });
    ["read_only_mode", "online_lookup_enabled", "save_secondary_poster"].forEach((k) => {
      const el = document.getElementById(`set-${k}`);
      if (el) el.checked = (st[k] || "").toLowerCase() === "true";
    });

    document.getElementById("telegramModuleBadge").textContent = tData.telethon_installed
      ? "Telethon نصب است (آماده فاز ۶)"
      : "ماژول مستقل آماده (Telethon اختیاری)";
    const srcWrap = document.getElementById("telegramSourcesWrap");
    srcWrap.innerHTML = tData.sources.length
      ? `<table><thead><tr><th>عنوان</th><th>نوع</th><th>آیدی / آدرس</th><th>حالت</th><th>حذف</th></tr></thead><tbody>
        ${tData.sources.map((x) => `<tr><td>${esc(x.title)}</td><td>${esc(x.source_type)}</td><td class="ltr">${esc(x.identifier)}</td><td><span class="badge badge-ok">فقط‌خواندنی</span></td><td><button class="btn btn-sm btn-danger tg-del-btn" data-id="${x.id}">حذف</button></td></tr>`).join("")}
        </tbody></table>`
      : `<div style="font-size:12.5px;color:var(--text-muted);">هنوز منبعی ثبت نشده است.</div>`;
    srcWrap.querySelectorAll(".tg-del-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/telegram/sources/${b.dataset.id}`, { method: "DELETE" });
        loadSettingsView();
      });
    });
  } catch (e) {
    toast(e.message, "err");
  }
}

/* --- Event Bindings --- */
function init() {
  // Navigation
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.addEventListener("click", (e) => {
    const gotoBtn = e.target.closest("[data-goto]");
    if (gotoBtn) switchView(gotoBtn.dataset.goto);
  });
  document.getElementById("mobileMenuBtn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("open");
  });

  // Theme toggle
  const savedTheme = localStorage.getItem("smam_theme") || "dark";
  document.documentElement.setAttribute("data-theme", savedTheme);
  const themeBtn = document.getElementById("themeToggleBtn");
  themeBtn.textContent = savedTheme === "dark" ? "پوسته روشن" : "پوسته تیره";
  themeBtn.addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("smam_theme", next);
    themeBtn.textContent = next === "dark" ? "پوسته روشن" : "پوسته تیره";
  });

  // Modal close
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("modalBackdrop").addEventListener("click", (e) => {
    if (e.target.id === "modalBackdrop") closeModal();
  });

  // Quick topbar scan
  document.getElementById("quickScanSelectedBtn").addEventListener("click", () => startScan([]));
  document.getElementById("bannerPauseBtn").addEventListener("click", async () => { await api("/api/scan/pause", { method: "POST" }); toast("درخواست توقف موقت ثبت شد."); });
  document.getElementById("bannerCancelBtn").addEventListener("click", async () => { await api("/api/scan/cancel", { method: "POST" }); toast("درخواست لغو ثبت شد."); });

  // Parse tester
  async function runParseTest() {
    const name = document.getElementById("parseTestInput").value.trim();
    if (!name) return;
    const p = await api("/api/parse-test", { method: "POST", body: JSON.stringify({ name, is_file: true }) });
    document.getElementById("parseTestOutput").innerHTML = `
      <div class="chip-row">
        <span class="badge badge-info">نام انگلیسی: ${esc(p.title_en || "—")}</span>
        <span class="badge badge-ok">نام فارسی: ${esc(p.title_fa || "—")}</span>
        <span class="badge">سال: ${p.year || "—"}</span>
        <span class="badge">فصل: ${p.season ?? "—"}</span>
        <span class="badge">قسمت: ${p.episode ?? "—"}</span>
        <span class="badge">قسمت اصلی: ${p.abs_episode ?? "—"}</span>
        <span class="badge">بخش: ${p.part ?? "—"}</span>
        <span class="badge badge-warn">کیفیت: ${esc(p.quality || "—")}</span>
      </div>`;
  }
  document.getElementById("parseTestBtn").addEventListener("click", runParseTest);
  document.querySelectorAll(".parse-sample").forEach((c) => {
    c.addEventListener("click", () => {
      document.getElementById("parseTestInput").value = c.dataset.sample;
      runParseTest();
    });
  });

  // Drives actions
  document.getElementById("refreshDrivesBtn").addEventListener("click", async () => { await api("/api/drives/refresh", { method: "POST" }); loadDrives(); toast("فهرست درایوها به‌روزرسانی شد."); });
  document.getElementById("selectAllDrivesBtn").addEventListener("click", async () => { await api("/api/drives/select-all", { method: "POST", body: JSON.stringify({ selected: true }) }); loadDrives(); });
  document.getElementById("deselectAllDrivesBtn").addEventListener("click", async () => { await api("/api/drives/select-all", { method: "POST", body: JSON.stringify({ selected: false }) }); loadDrives(); });
  document.getElementById("scanSelectedDrivesBtn").addEventListener("click", () => startScan([]));
  document.getElementById("addCustomDriveBtn").addEventListener("click", async () => {
    try {
      await api("/api/drives/custom", {
        method: "POST",
        body: JSON.stringify({
          path: document.getElementById("customDrivePath").value.trim(),
          display_name: document.getElementById("customDriveName").value.trim(),
          media_hint: document.getElementById("customDriveHint").value,
          select: true,
        }),
      });
      document.getElementById("customDrivePath").value = "";
      document.getElementById("customDriveName").value = "";
      toast("مسیر سفارشی اضافه و انتخاب شد.");
      loadDrives();
    } catch (e) {
      toast(e.message, "err");
    }
  });

  // Search
  document.getElementById("searchSubmitBtn").addEventListener("click", () => runSearch());
  document.getElementById("searchQueryInput").addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(); });
  document.querySelectorAll(".search-chip").forEach((c) => c.addEventListener("click", () => runSearch(c.dataset.q)));

  // Media filters
  document.getElementById("mediaFilterType").addEventListener("change", loadMediaLibrary);
  document.getElementById("mediaFilterCompleteness").addEventListener("change", loadMediaLibrary);
  document.getElementById("mediaRefreshBtn").addEventListener("click", loadMediaLibrary);

  // Scanner controls
  document.getElementById("scannerStartBtn").addEventListener("click", () => startScan([], document.getElementById("scanTypeSelect").value));
  document.getElementById("scannerPauseBtn").addEventListener("click", async () => { await api("/api/scan/pause", { method: "POST" }); toast("درخواست توقف موقت ثبت شد."); });
  document.getElementById("scannerCancelBtn").addEventListener("click", async () => { await api("/api/scan/cancel", { method: "POST" }); toast("درخواست لغو ثبت شد."); });
  document.getElementById("scannerRefreshHistoryBtn").addEventListener("click", loadScannerView);

  // Incoming & Organizer
  document.getElementById("analyzeIncomingBtn").addEventListener("click", runIncomingPreview);
  document.getElementById("orgRunPreviewBtn").addEventListener("click", () => {
    if (!document.getElementById("incomingFolderInput").value.trim()) switchView("incoming");
    else runIncomingPreview();
  });
  document.getElementById("orgApplyBtn").addEventListener("click", async () => {
    if (!STATE.lastOrganizerPreview) return;
    const chosen = [];
    document.querySelectorAll(".org-item-cb:checked").forEach((cb) => {
      chosen.push(STATE.lastOrganizerPreview.items[Number(cb.dataset.idx)]);
    });
    if (!chosen.length) {
      toast("موردی برای انتقال انتخاب نشده است.", "warn");
      return;
    }
    if (!confirm(`آیا مطمئن هستید که ${chosen.length} فایل انتخاب‌شده به مسیرهای پیشنهادی منتقل شوند؟ (هیچ فایلی بازنویسی نمی‌شود)`)) return;
    try {
      const res = await api("/api/organizer/apply", {
        method: "POST",
        body: JSON.stringify({ items: chosen, user_confirmed: true }),
      });
      toast(`${res.moved_count} فایل با موفقیت منتقل شد (${res.skipped_count} رد شد، ${res.error_count} خطا).`);
      runIncomingPreview();
    } catch (e) {
      toast(e.message, "err");
    }
  });

  // Aliases
  document.getElementById("aliasAddBtn").addEventListener("click", async () => {
    try {
      await api("/api/aliases", {
        method: "POST",
        body: JSON.stringify({
          primary_name: document.getElementById("aliasPrimaryInput").value.trim(),
          alias_name: document.getElementById("aliasSecondaryInput").value.trim(),
        }),
      });
      document.getElementById("aliasPrimaryInput").value = "";
      document.getElementById("aliasSecondaryInput").value = "";
      toast("نام جایگزین ذخیره شد.");
      loadAliases();
    } catch (e) {
      toast(e.message, "err");
    }
  });
  document.getElementById("aliasSearchInput").addEventListener("input", loadAliases);

  // Posters & Episodes
  document.getElementById("posterMissingOnly").addEventListener("change", loadPostersView);
  document.getElementById("postersRefreshBtn").addEventListener("click", loadPostersView);
  document.getElementById("episodesIssuesOnly").addEventListener("change", loadEpisodesOverview);
  document.getElementById("episodesRefreshBtn").addEventListener("click", loadEpisodesOverview);

  // Logs tabs
  document.querySelectorAll("[data-logtab]").forEach((t) => {
    t.addEventListener("click", () => {
      STATE.logTab = t.dataset.logtab;
      document.querySelectorAll("[data-logtab]").forEach((x) => x.classList.toggle("active", x === t));
      loadLogsView();
    });
  });

  // Settings & Telegram
  document.getElementById("saveSettingsBtn").addEventListener("click", async () => {
    const values = {};
    ["folder_template", "poster_filename", "incoming_folder", "tmdb_api_key", "fuzzy_threshold", "preferred_quality"].forEach((k) => {
      values[k] = document.getElementById(`set-${k}`).value;
    });
    ["read_only_mode", "online_lookup_enabled", "save_secondary_poster"].forEach((k) => {
      values[k] = document.getElementById(`set-${k}`).checked ? "true" : "false";
    });
    try {
      await api("/api/settings", { method: "PATCH", body: JSON.stringify({ values }) });
      toast("تنظیمات ذخیره شد.");
      loadDashboard();
    } catch (e) {
      toast(e.message, "err");
    }
  });

  document.getElementById("tgAddBtn").addEventListener("click", async () => {
    try {
      await api("/api/telegram/sources", {
        method: "POST",
        body: JSON.stringify({
          title: document.getElementById("tgTitle").value.trim(),
          source_type: document.getElementById("tgType").value,
          identifier: document.getElementById("tgIdentifier").value.trim(),
        }),
      });
      document.getElementById("tgTitle").value = "";
      document.getElementById("tgIdentifier").value = "";
      toast("منبع تلگرام/سایت ثبت شد.");
      loadSettingsView();
    } catch (e) {
      toast(e.message, "err");
    }
  });

  loadDashboard();
  runParseTest();
}

document.addEventListener("DOMContentLoaded", init);
