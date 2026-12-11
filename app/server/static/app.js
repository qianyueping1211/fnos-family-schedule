// 家庭排班排课 Frontend Application
(function () {
  const WEEKDAY_NAMES = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

  const state = {
    view: "month",
    // Default to today's month
    currentYear: new Date().getFullYear(),
    currentMonth: new Date().getMonth() + 1,
    weekAnchorDate: formatDate(new Date()),
    selectedDate: formatDate(new Date()),
    settings: null,
    subjects: [],
    monthDaysMap: {},
    weekDays: [],
    weeklyRules: [],
    editingCyclePattern: []
  };

  // -------------------- Utilities --------------------

  function pad(n) {
    return String(n).padStart(2, "0");
  }

  function formatDate(d) {
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  function parseDateStr(str) {
    const [y, m, d] = str.split("-").map(Number);
    return new Date(y, m - 1, d);
  }

  function addDays(dateStr, delta) {
    const d = parseDateStr(dateStr);
    d.setDate(d.getDate() + delta);
    return formatDate(d);
  }

  function parseTimeToMin(t) {
    const [h, m] = t.split(":").map(Number);
    return h * 60 + m;
  }

  function formatMinToTime(m) {
    return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, type = "info") {
    const container = document.getElementById("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3000);
  }

  const API_BASE = window.location.pathname.startsWith("/app/family-schedule") ? "/app/family-schedule" : "";

  async function api(url, options = {}) {
    const fullUrl = url.startsWith("/") ? `${API_BASE}${url}` : url;
    const res = await fetch(fullUrl, {
      headers: { "Content-Type": "application/json" },
      ...options
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `请求失败 (${res.status})`);
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function hexToLightBg(hex) {
    const clean = hex.replace("#", "");
    if (clean.length !== 6) return { bg: "#f1f5f9", border: "#cbd5e1" };
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    const mix = (c, pct) => Math.round(c + (255 - c) * pct);
    const toHex = (v) => v.toString(16).padStart(2, "0");
    return {
      bg: `#${toHex(mix(r, 0.9))}${toHex(mix(g, 0.9))}${toHex(mix(b, 0.9))}`,
      border: `#${toHex(mix(r, 0.55))}${toHex(mix(g, 0.55))}${toHex(mix(b, 0.55))}`
    };
  }

  // -------------------- Data Loading --------------------

  async function loadMonthView() {
    const firstDay = new Date(state.currentYear, state.currentMonth - 1, 1);
    const startWeekday = firstDay.getDay(); // 0=Sun
    const gridStart = new Date(state.currentYear, state.currentMonth - 1, 1 - startWeekday);
    const gridEnd = new Date(gridStart);
    gridEnd.setDate(gridStart.getDate() + 41); // 6 weeks = 42 cells

    const startStr = formatDate(gridStart);
    const endStr = formatDate(gridEnd);

    const data = await api(`/api/calendar?start=${startStr}&end=${endStr}`);
    state.settings = data.settings;
    state.subjects = data.subjects;
    state.monthDaysMap = {};
    for (const day of data.days) {
      state.monthDaysMap[day.date] = day;
    }

    renderShiftLegend();
    renderMonthGrid(data.days);

    // Ensure selectedDate is in current month or keep valid
    if (!state.monthDaysMap[state.selectedDate]) {
      const todayStr = formatDate(new Date());
      if (state.monthDaysMap[todayStr] && todayStr.startsWith(`${state.currentYear}-${pad(state.currentMonth)}`)) {
        state.selectedDate = todayStr;
      } else {
        state.selectedDate = `${state.currentYear}-${pad(state.currentMonth)}-01`;
      }
    }
    await renderDayDrawer(state.selectedDate);
  }

  async function loadWeekView() {
    const anchor = parseDateStr(state.weekAnchorDate);
    const start = new Date(anchor);
    start.setDate(anchor.getDate() - anchor.getDay()); // Sunday
    const end = new Date(start);
    end.setDate(start.getDate() + 6);

    const startStr = formatDate(start);
    const endStr = formatDate(end);
    const data = await api(`/api/calendar?start=${startStr}&end=${endStr}`);
    state.settings = data.settings;
    state.subjects = data.subjects;
    state.weekDays = data.days;

    document.getElementById("weekTitle").textContent = `${startStr} 至 ${endStr}`;
    renderWeekGrid(data.days);
  }

  async function loadWeeklyRules() {
    const [rulesRes, subjRes, settingsRes] = await Promise.all([
      api("/api/weekly-rules"),
      api("/api/subjects"),
      api("/api/settings")
    ]);
    state.weeklyRules = rulesRes.rules;
    state.subjects = subjRes.subjects;
    state.settings = settingsRes;
    renderWeeklyRules();
  }

  async function loadSettingsView() {
    const [settingsRes, subjRes, healthRes] = await Promise.all([
      api("/api/settings"),
      api("/api/subjects"),
      api("/api/health")
    ]);
    state.settings = settingsRes;
    state.subjects = subjRes.subjects;
    state.editingCyclePattern = [...(settingsRes.cycle_pattern || [])];
    const verEl = document.getElementById("updateCurrentVer");
    if (verEl && healthRes?.version) verEl.textContent = `v${healthRes.version}`;
    renderSettingsView();
  }

  async function refreshActiveView() {
    if (state.view === "month") await loadMonthView();
    else if (state.view === "week") await loadWeekView();
    else if (state.view === "weekly") await loadWeeklyRules();
    else if (state.view === "settings") await loadSettingsView();
  }

  // -------------------- Render: Month View --------------------

  function renderShiftLegend() {
    const el = document.getElementById("shiftLegend");
    const types = state.settings?.shift_types || [];
    el.innerHTML = types
      .map(
        (t) => `<span class="legend-item"><span class="legend-dot" style="background:${t.bg}"></span>${escapeHtml(t.name)}</span>`
      )
      .join("");
  }

  function openMobileDrawer() {
    if (window.innerWidth > 1024) return;
    document.getElementById("dayDrawer")?.classList.add("mobile-open");
    document.getElementById("dayDrawerBackdrop")?.classList.remove("hidden");
  }

  function closeMobileDrawer() {
    document.getElementById("dayDrawer")?.classList.remove("mobile-open");
    document.getElementById("dayDrawerBackdrop")?.classList.add("hidden");
  }

  function renderMonthGrid(days) {
    document.getElementById("monthTitle").textContent = `${state.currentYear}年${pad(state.currentMonth)}月`;
    const grid = document.getElementById("monthGrid");
    const todayStr = formatDate(new Date());
    const curPrefix = `${state.currentYear}-${pad(state.currentMonth)}-`;

    grid.innerHTML = days
      .map((day) => {
        const isCurrentMonth = day.date.startsWith(curPrefix);
        const isToday = day.date === todayStr;
        const isSelected = day.date === state.selectedDate;
        const dayNum = day.date.slice(8);
        const lunar = window.LunarHelper.getLunarInfo(day.date);

        const maxVisible = 3;
        const coursesHtml = day.courses
          .slice(0, maxVisible)
          .map(
            (c) => `
            <div class="course-mini ${c.has_conflict ? "conflict" : ""}"
                 style="background:${c.bg};border-left-color:${c.color};color:${c.color}"
                 title="${escapeHtml(c.subject_name)} ${c.start_time}-${c.end_time}">
              <span class="course-mini-time">${c.start_time}</span>
              <span class="course-mini-hour">${c.start_time.slice(0, 2)}</span>
              <span>${escapeHtml(c.subject_name)}</span>
            </div>`
          )
          .join("");
        const moreHtml =
          day.courses.length > maxVisible
            ? `<div class="course-more">+${day.courses.length - maxVisible} 节课</div>`
            : "";

        return `
          <div class="day-cell ${isCurrentMonth ? "" : "other-month"} ${isToday ? "is-today" : ""} ${isSelected ? "selected" : ""} ${day.has_conflict ? "has-conflict" : ""}"
               data-date="${day.date}">
            <div class="day-cell-top">
              ${lunar.isHoliday ? '<span class="holiday-tag">假</span>' : ""}
              <span class="day-num">${dayNum}</span>
              <span class="lunar-label ${lunar.isHighlight ? "highlight" : ""}">${escapeHtml(lunar.label)}</span>
              ${day.has_conflict ? '<span class="conflict-tag" title="当天存在课程重叠或空档不足">冲突</span>' : ""}
            </div>
            <div class="shift-pill" style="background:${day.shift.bg};color:${day.shift.text || "#fff"}">
              <span>${escapeHtml(day.shift.name)}</span>
              ${day.shift.is_override ? '<span class="shift-override-dot">调</span>' : ""}
            </div>
            <div class="cell-courses">${coursesHtml}${moreHtml}</div>
          </div>`;
      })
      .join("");

    grid.querySelectorAll(".day-cell").forEach((cell) => {
      cell.addEventListener("click", () => {
        const d = cell.dataset.date;
        state.selectedDate = d;
        grid.querySelectorAll(".day-cell.selected").forEach((el) => el.classList.remove("selected"));
        cell.classList.add("selected");
        renderDayDrawer(d);
        openMobileDrawer();
      });
    });
  }

  async function renderDayDrawer(dateStr) {
    const day = state.monthDaysMap[dateStr];
    if (!day) return;

    const dt = parseDateStr(dateStr);
    const lunar = window.LunarHelper.getLunarInfo(dateStr);
    document.getElementById("drawerDateTitle").textContent = `${dateStr} ${WEEKDAY_NAMES[dt.getDay()]}`;
    document.getElementById("drawerLunarSub").textContent = `农历 ${lunar.lunarMonth}${lunar.lunarDay}${lunar.isHighlight ? " · " + lunar.label : ""}`;

    // Shift picker
    const shiftTypes = state.settings?.shift_types || [];
    const picker = document.getElementById("drawerShiftPicker");
    picker.innerHTML = shiftTypes
      .map(
        (st) => `
        <button class="shift-choice ${day.shift.code === st.code ? "active" : ""}"
                style="background:${st.bg}"
                data-shift="${st.code}">
          ${escapeHtml(st.name)}
        </button>`
      )
      .join("");

    picker.querySelectorAll(".shift-choice").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/shifts/${dateStr}`, {
            method: "PUT",
            body: JSON.stringify({ shift_code: btn.dataset.shift })
          });
          showToast(`已将 ${dateStr} 调整为「${btn.textContent.trim()}」`, "success");
          await loadMonthView();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });

    const resetBtn = document.getElementById("btnResetShift");
    const shiftHint = document.getElementById("drawerShiftHint");
    if (day.shift.is_override) {
      resetBtn.classList.remove("hidden");
      const cycleShift = shiftTypes.find((s) => s.code === day.shift.cycle_code);
      shiftHint.textContent = `已手动调班（原周期为：${cycleShift ? cycleShift.name : day.shift.cycle_code}）`;
    } else {
      resetBtn.classList.add("hidden");
      shiftHint.textContent = "按轮班周期自动排班，点击上方按钮可临时调班";
    }

    // Course list
    const minGap = state.settings?.min_gap_min ?? 30;
    const defDur = state.settings?.default_duration_min ?? 150;
    document.getElementById("drawerRuleBadge").textContent = `${(defDur / 60).toFixed(1).replace(/\.0$/, "")}h + ${minGap}min空档`;

    const listEl = document.getElementById("drawerCourseList");
    if (!day.courses.length) {
      listEl.innerHTML = `<div class="empty-state">当天暂无课程，可点击下方推荐时段快速排课</div>`;
    } else {
      const parts = [];
      if (day.has_conflict && day.conflict_messages && day.conflict_messages.length) {
        parts.push(`
          <div class="conflict-banner">
            <strong>⚠ 当天课程存在冲突，请及时调整：</strong>
            <ul>${day.conflict_messages.map((m) => `<li>${escapeHtml(m)}</li>`).join("")}</ul>
          </div>
        `);
      }
      day.courses.forEach((c, idx) => {
        if (idx > 0) {
          const prev = day.courses[idx - 1];
          const gap = c.gap_before_min;
          const sameSubject = prev.subject_id === c.subject_id;
          if (!sameSubject || gap >= minGap) {
            const ok = gap >= minGap;
            const label =
              gap < 0
                ? `⚠ 冲突 ${Math.abs(gap)} 分钟`
                : ok
                  ? `✓ 课间空档 ${gap} 分钟`
                  : `⚠ 空档不足：仅 ${gap} 分钟（需 ≥ ${minGap} 分钟）`;
            parts.push(`<div class="gap-indicator ${ok ? "ok" : "bad"}">${label}</div>`);
          }
        }
        const isDatedWeekly = Boolean(c.effective_from || c.effective_until);
        const typeLabel =
          c.type === "weekly"
            ? isDatedWeekly
              ? "周期课·阶段"
              : "周期课·长期"
            : c.type === "rescheduled"
              ? "临时调课"
              : "单次排课";
        const meta = [c.location, c.note].filter(Boolean).join(" · ");
        parts.push(`
          <div class="course-card" style="border-left-color:${c.color};background:${c.bg}">
            <div class="course-card-top">
              <div class="course-card-title" style="color:${c.color}">
                <span>${escapeHtml(c.subject_name)}</span>
                <span class="course-type-tag">${typeLabel}</span>
              </div>
              <span class="badge-muted">${c.duration_min}分钟</span>
            </div>
            <div class="course-card-time">${c.start_time} - ${c.end_time}</div>
            ${meta ? `<div class="course-card-meta">${escapeHtml(meta)}</div>` : ""}
            <div class="course-card-actions">
              ${
                c.type === "weekly"
                  ? `<button class="btn btn-ghost btn-xs" data-action="reschedule" data-rule="${c.rule_id}" data-date="${dateStr}">临时调课</button>
                     <button class="btn btn-danger-ghost btn-xs" data-action="cancel-weekly" data-rule="${c.rule_id}" data-date="${dateStr}">取消本次</button>`
                  : `<button class="btn btn-ghost btn-xs" data-action="edit-inst" data-id="${c.instance_id}">编辑</button>
                     <button class="btn btn-danger-ghost btn-xs" data-action="del-inst" data-id="${c.instance_id}">删除</button>`
              }
            </div>
          </div>
        `);
      });
      listEl.innerHTML = parts.join("");

      listEl.querySelectorAll("button[data-action]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const action = btn.dataset.action;
          if (action === "edit-inst") {
            const inst = day.courses.find((x) => String(x.instance_id) === btn.dataset.id);
            if (inst) openCourseModal({ mode: "edit", course: inst });
          } else if (action === "del-inst") {
            if (!confirm("确定删除这节排课吗？")) return;
            await api(`/api/courses/${btn.dataset.id}`, { method: "DELETE" });
            showToast("已删除课程", "success");
            await loadMonthView();
          } else if (action === "cancel-weekly") {
            if (!confirm(`确定仅取消 ${dateStr} 这一天的周期课程吗？（不影响其他周）`)) return;
            await api(`/api/weekly-rules/${btn.dataset.rule}/cancel`, {
              method: "POST",
              body: JSON.stringify({ date: dateStr })
            });
            showToast("已取消本次课程", "success");
            await loadMonthView();
          } else if (action === "reschedule") {
            const c = day.courses.find((x) => String(x.rule_id) === btn.dataset.rule);
            if (c) openCourseModal({ mode: "reschedule", course: c });
          }
        });
      });
    }

    // Recommend slots (async background load so mobile popup opens in 0ms)
    const recEl = document.getElementById("drawerRecommendSlots");
    recEl.innerHTML = `<span class="hint-text">正在计算推荐时段...</span>`;
    api(`/api/recommend-slots?date=${dateStr}`)
      .then((rec) => {
        if (state.selectedDate !== dateStr) return;
        if (!rec.slots.length) {
          recEl.innerHTML = `<span class="hint-text">当天已排满，无符合 ${rec.duration_min} 分钟 + ${rec.min_gap_min} 分钟空档的时段</span>`;
        } else {
          recEl.innerHTML = rec.slots
            .slice(0, 6)
            .map(
              (s) => `<button class="slot-chip" data-start="${s.start_time}">${s.start_time}-${s.end_time}</button>`
            )
            .join("");
          recEl.querySelectorAll(".slot-chip").forEach((chip) => {
            chip.addEventListener("click", () => {
              openCourseModal({ mode: "create", date: dateStr, startTime: chip.dataset.start });
            });
          });
        }
      })
      .catch(() => {
        if (state.selectedDate === dateStr) recEl.innerHTML = "";
      });
  }

  // -------------------- Render: Week View --------------------

  function renderWeekGrid(days) {
    const wrapper = document.getElementById("weekGridWrapper");
    const startHour = 7;
    const endHour = 22;
    const hourHeight = 48; // px per hour
    const totalHeight = (endHour - startHour) * hourHeight;
    const todayStr = formatDate(new Date());

    const headCells = days
      .map((d) => {
        const dt = parseDateStr(d.date);
        const isToday = d.date === todayStr;
        return `
          <div class="week-head-cell ${isToday ? "is-today" : ""} ${d.has_conflict ? "has-conflict" : ""}">
            <div class="week-head-date">${WEEKDAY_NAMES[dt.getDay()]} ${d.date.slice(5)} ${d.has_conflict ? '<span class="week-conflict-pill">⚠冲突</span>' : ""}</div>
            <div class="shift-pill" style="background:${d.shift.bg};color:${d.shift.text || "#fff"}">
              ${escapeHtml(d.shift.name)}${d.shift.is_override ? ' <span class="shift-override-dot">调</span>' : ""}
            </div>
          </div>`;
      })
      .join("");

    let hoursHtml = "";
    for (let h = startHour; h < endHour; h++) {
      hoursHtml += `<div class="week-hour-label">${pad(h)}:00</div>`;
    }

    const dayColsHtml = days
      .map((d) => {
        const blocks = d.courses
          .map((c, idx) => {
            const top = ((c.start_min - startHour * 60) / 60) * hourHeight;
            const height = Math.max(24, (c.duration_min / 60) * hourHeight);
            const overlapOffset = c.has_conflict && idx % 2 === 1 ? "left:22px;right:2px;z-index:2;" : "";
            return `
              <div class="week-course-block ${c.has_conflict ? "conflict" : ""}"
                   data-date="${d.date}"
                   data-uid="${c.uid}"
                   style="top:${top}px;height:${height}px;${overlapOffset}background:${c.bg};border-color:${c.has_conflict ? "#dc2626" : c.border};border-left-color:${c.color};color:${c.color}">
                <div class="w-title">${c.has_conflict ? "⚠ " : ""}${escapeHtml(c.subject_name)}</div>
                <div class="w-time">${c.start_time}-${c.end_time}</div>
                ${c.location ? `<div class="w-time">${escapeHtml(c.location)}</div>` : ""}
              </div>`;
          })
          .join("");
        return `<div class="week-day-col" data-date="${d.date}" style="height:${totalHeight}px">${blocks}</div>`;
      })
      .join("");

    wrapper.innerHTML = `
      <div class="week-grid">
        <div class="week-head">
          <div class="week-head-cell">时间</div>
          ${headCells}
        </div>
        <div class="week-body">
          <div class="week-time-col">${hoursHtml}</div>
          ${dayColsHtml}
        </div>
      </div>`;

    wrapper.querySelectorAll(".week-day-col").forEach((col) => {
      col.addEventListener("click", (e) => {
        if (e.target.closest(".week-course-block")) return;
        const rect = col.getBoundingClientRect();
        const y = e.clientY - rect.top;
        const rawMin = startHour * 60 + Math.floor((y / hourHeight) * 60);
        const snapped = Math.floor(rawMin / 30) * 30;
        openCourseModal({ mode: "create", date: col.dataset.date, startTime: formatMinToTime(snapped) });
      });
    });

    wrapper.querySelectorAll(".week-course-block").forEach((blk) => {
      blk.addEventListener("click", (e) => {
        e.stopPropagation();
        const day = state.weekDays.find((x) => x.date === blk.dataset.date);
        const c = day?.courses.find((x) => x.uid === blk.dataset.uid);
        if (!c) return;
        if (c.type === "weekly") {
          openCourseModal({ mode: "reschedule", course: c });
        } else {
          openCourseModal({ mode: "edit", course: c });
        }
      });
    });
  }

  // -------------------- Render: Weekly Rules --------------------

  function formatWeekdaysLabel(wds) {
    const arr = Array.isArray(wds) && wds.length ? [...new Set(wds.map(Number))] : [];
    if (arr.length === 7) return "每天";
    const sorted = arr.sort((a, b) => (a === 0 ? 7 : a) - (b === 0 ? 7 : b));
    const key = sorted.join(",");
    if (key === "1,2,3,4,5") return "工作日（周一至周五）";
    if (key === "6,0") return "周末（周六、周日）";
    return sorted.map((w) => WEEKDAY_NAMES[w]).join("、");
  }

  function renderWeeklyRules() {
    const container = document.getElementById("weeklyRulesList");
    if (!state.weeklyRules.length) {
      container.innerHTML = `<div class="empty-state">尚未添加每周周期课，点击右上角「+ 添加周期课」开始设置。</div>`;
      return;
    }

    const conflictRulesCount = state.weeklyRules.filter((r) => r.has_conflict).length;
    const summaryBanner = conflictRulesCount
      ? `<div class="conflict-banner weekly-summary-banner"><strong>⚠ 课程冲突提醒：</strong>当前有 ${conflictRulesCount} 条启用中的周期课存在时间重叠或课间空档不足，请核对下方标红卡片。</div>`
      : "";

    const renderCard = (r) => {
      const range =
        r.effective_from || r.effective_until
          ? `生效期：${r.effective_from || "不限"} ~ ${r.effective_until || "不限"}`
          : "长期有效";
      const meta = [r.location, r.note].filter(Boolean).join(" · ");
      const conflictHtml =
        r.has_conflict && r.conflict_messages?.length
          ? `<div class="rule-conflict-note">${r.conflict_messages.map((m) => `<div>⚠ ${escapeHtml(m)}</div>`).join("")}</div>`
          : "";
      return `
        <div class="rule-card ${r.active ? "" : "inactive"} ${r.has_conflict ? "has-conflict" : ""}" style="border-left-color:${r.color}">
          <div class="course-card-top">
            <div class="course-card-title" style="color:${r.color}">
              <span>${escapeHtml(formatWeekdaysLabel(r.weekdays || [r.weekday]))} · ${escapeHtml(r.subject_name)}</span>
            </div>
            <span class="badge-muted">${r.has_conflict ? "⚠ 冲突" : r.active ? "启用中" : "已停用"}</span>
          </div>
          <div class="course-card-time">${r.start_time} - ${r.end_time}（${r.duration_min} 分钟）</div>
          <div class="course-card-meta">${escapeHtml(range)}${meta ? " · " + escapeHtml(meta) : ""}</div>
          ${conflictHtml}
          <div class="course-card-actions">
            <button class="btn btn-ghost btn-xs" data-rule-action="edit" data-id="${r.id}">编辑</button>
            <button class="btn btn-ghost btn-xs" data-rule-action="toggle" data-id="${r.id}">${r.active ? "停用" : "启用"}</button>
            <button class="btn btn-danger-ghost btn-xs" data-rule-action="delete" data-id="${r.id}">删除</button>
          </div>
        </div>`;
    };

    const longTermRules = state.weeklyRules
      .filter((r) => !r.effective_from && !r.effective_until)
      .sort((a, b) => (a.weekday === 0 ? 7 : a.weekday) - (b.weekday === 0 ? 7 : b.weekday) || a.start_time.localeCompare(b.start_time));
    const datedRules = state.weeklyRules
      .filter((r) => r.effective_from || r.effective_until)
      .sort((a, b) => (a.effective_from || "").localeCompare(b.effective_from || "") || a.start_time.localeCompare(b.start_time));

    const sections = [];
    if (longTermRules.length) {
      sections.push(`
        <div class="weekly-group">
          <h3 class="weekly-group-title">长期课程（${longTermRules.length}）</h3>
          <div class="weekly-group-grid">${longTermRules.map(renderCard).join("")}</div>
        </div>
      `);
    }
    if (datedRules.length) {
      sections.push(`
        <div class="weekly-group">
          <h3 class="weekly-group-title">阶段课程（${datedRules.length}）</h3>
          <div class="weekly-group-grid">${datedRules.map(renderCard).join("")}</div>
        </div>
      `);
    }

    container.innerHTML = summaryBanner + sections.join("");

    container.querySelectorAll("button[data-rule-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.dataset.id);
        const rule = state.weeklyRules.find((x) => x.id === id);
        if (!rule) return;
        const action = btn.dataset.ruleAction;
        if (action === "edit") {
          openWeeklyModal(rule);
        } else if (action === "toggle") {
          try {
            await api(`/api/weekly-rules/${id}`, {
              method: "PUT",
              body: JSON.stringify({ active: !rule.active })
            });
            showToast(rule.active ? "已停用周期课" : "已启用周期课", "success");
            await loadWeeklyRules();
          } catch (err) {
            showToast(err.message, "error");
          }
        } else if (action === "delete") {
          if (!confirm("确定删除这条每周周期课规则吗？")) return;
          await api(`/api/weekly-rules/${id}`, { method: "DELETE" });
          showToast("已删除周期课", "success");
          await loadWeeklyRules();
        }
      });
    });
  }

  // -------------------- Render: Settings --------------------

  function renderSettingsView() {
    const s = state.settings;
    document.getElementById("cfgCycleStartDate").value = s.cycle_start_date;
    document.getElementById("cfgDefaultDuration").value = s.default_duration_min;
    document.getElementById("cfgMinGap").value = s.min_gap_min;
    document.getElementById("cfgDayStart").value = s.day_start_time;
    document.getElementById("cfgDayEnd").value = s.day_end_time;
    const proxyInput = document.getElementById("cfgUpdateProxy");
    if (proxyInput) proxyInput.value = s.update_proxy || "";

    renderCycleEditor();

    // Add shift buttons
    const addRow = document.getElementById("cycleAddButtons");
    addRow.innerHTML = (s.shift_types || [])
      .map(
        (st) => `<button type="button" class="btn btn-xs" style="background:${st.bg};color:#fff" data-add-shift="${st.code}">+ ${escapeHtml(st.name)}</button>`
      )
      .join("");
    addRow.querySelectorAll("button[data-add-shift]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.editingCyclePattern.push(btn.dataset.addShift);
        renderCycleEditor();
      });
    });

    // Subjects list
    const subjEl = document.getElementById("settingsSubjectList");
    subjEl.innerHTML = state.subjects
      .map(
        (sub) => `
        <div class="subject-row">
          <div class="subject-pill">
            <span class="subject-swatch" style="background:${sub.color}"></span>
            <span>${escapeHtml(sub.name)}</span>
          </div>
          <button class="btn btn-danger-ghost btn-xs" data-del-subj="${sub.id}">删除</button>
        </div>`
      )
      .join("");
    subjEl.querySelectorAll("button[data-del-subj]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("删除科目将同时删除该科目下的课程记录，确定吗？")) return;
        await api(`/api/subjects/${encodeURIComponent(btn.dataset.delSubj)}`, { method: "DELETE" });
        showToast("已删除科目", "success");
        await loadSettingsView();
      });
    });
  }

  function renderCycleEditor() {
    const shiftMap = Object.fromEntries((state.settings?.shift_types || []).map((t) => [t.code, t]));
    document.getElementById("cycleLenLabel").textContent = String(state.editingCyclePattern.length);
    const editor = document.getElementById("cycleEditor");
    editor.innerHTML = state.editingCyclePattern
      .map((code, idx) => {
        const st = shiftMap[code] || { name: code, bg: "#64748b" };
        return `
          <span class="cycle-item" style="background:${st.bg}">
            <span>第${idx + 1}天 ${escapeHtml(st.name)}</span>
            <button type="button" data-rm-idx="${idx}" title="移除">×</button>
          </span>`;
      })
      .join("");
    editor.querySelectorAll("button[data-rm-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.editingCyclePattern.length <= 1) {
          showToast("轮班周期至少保留 1 天", "error");
          return;
        }
        state.editingCyclePattern.splice(Number(btn.dataset.rmIdx), 1);
        renderCycleEditor();
      });
    });
  }

  // -------------------- Modals: Course & Weekly Rule --------------------

  function populateSubjectSelect(selectId, selectedVal) {
    const sel = document.getElementById(selectId);
    sel.innerHTML = state.subjects
      .map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.name)}</option>`)
      .join("");
    if (selectedVal) sel.value = selectedVal;
  }

  function updateEndPreview(startId, durId, previewId) {
    const startVal = document.getElementById(startId).value;
    const durVal = Number(document.getElementById(durId).value) || 0;
    const el = document.getElementById(previewId);
    if (!startVal || durVal <= 0) {
      el.textContent = "结束时间：--:--";
      return;
    }
    const endMin = parseTimeToMin(startVal) + durVal;
    if (endMin > 24 * 60) {
      el.textContent = "结束时间：超过当天 24:00";
    } else {
      el.textContent = `结束时间：${formatMinToTime(endMin)}（${(durVal / 60).toFixed(1).replace(/\.0$/, "")} 小时）`;
    }
  }

  async function refreshModalRecommendations() {
    const d = document.getElementById("courseDate").value;
    const dur = Number(document.getElementById("courseDuration").value) || 150;
    const editId = document.getElementById("courseEditId").value;
    const ruleId = document.getElementById("courseRescheduleRuleId").value;
    const srcDate = document.getElementById("courseRescheduleSourceDate").value;
    const container = document.getElementById("modalRecommendSlots");
    if (!d) return;

    const params = new URLSearchParams({ date: d, duration: String(dur) });
    if (editId) params.set("exclude_instance_id", editId);
    if (ruleId && srcDate === d) params.set("exclude_rule_id", ruleId);

    try {
      const rec = await api(`/api/recommend-slots?${params.toString()}`);
      if (!rec.slots.length) {
        container.innerHTML = `<span class="hint-text">当天暂无符合条件的空闲时段</span>`;
      } else {
        container.innerHTML = rec.slots
          .slice(0, 6)
          .map((s) => `<button type="button" class="slot-chip" data-start="${s.start_time}">${s.start_time}-${s.end_time}</button>`)
          .join("");
        container.querySelectorAll(".slot-chip").forEach((chip) => {
          chip.addEventListener("click", () => {
            document.getElementById("courseStart").value = chip.dataset.start;
            updateEndPreview("courseStart", "courseDuration", "courseEndPreview");
            document.getElementById("courseConflictBox").classList.add("hidden");
          });
        });
      }
    } catch {
      container.innerHTML = "";
    }
  }

  async function openCourseModal({ mode, date, startTime, course } = {}) {
    const defDur = state.settings?.default_duration_min ?? 150;
    document.getElementById("courseConflictBox").classList.add("hidden");
    document.getElementById("courseEditId").value = "";
    document.getElementById("courseRescheduleRuleId").value = "";
    document.getElementById("courseRescheduleSourceDate").value = "";

    populateSubjectSelect("courseSubject", course?.subject_id || state.subjects[0]?.id);

    if (mode === "edit" && course) {
      document.getElementById("courseModalTitle").textContent = "编辑单次排课";
      document.getElementById("courseEditId").value = String(course.instance_id);
      document.getElementById("courseDate").value = course.date;
      document.getElementById("courseStart").value = course.start_time;
      document.getElementById("courseDuration").value = String(course.duration_min);
      document.getElementById("courseLocation").value = course.location || "";
      document.getElementById("courseNote").value = course.note || "";
    } else if (mode === "reschedule" && course) {
      document.getElementById("courseModalTitle").textContent = `临时调课（原 ${course.date} ${course.subject_name}）`;
      document.getElementById("courseRescheduleRuleId").value = String(course.rule_id);
      document.getElementById("courseRescheduleSourceDate").value = course.date;
      document.getElementById("courseDate").value = course.date;
      document.getElementById("courseStart").value = course.start_time;
      document.getElementById("courseDuration").value = String(course.duration_min);
      document.getElementById("courseLocation").value = course.location || "";
      document.getElementById("courseNote").value = `由 ${course.date} 调课`;
    } else {
      document.getElementById("courseModalTitle").textContent = "新增单次排课";
      document.getElementById("courseDate").value = date || state.selectedDate;
      document.getElementById("courseStart").value = startTime || "09:00";
      document.getElementById("courseDuration").value = String(defDur);
      document.getElementById("courseLocation").value = "";
      document.getElementById("courseNote").value = "";
    }

    updateEndPreview("courseStart", "courseDuration", "courseEndPreview");
    document.getElementById("courseModal").classList.remove("hidden");
    await refreshModalRecommendations();
  }

  function setSelectedWeekdays(wds) {
    const set = new Set(wds.map(Number));
    document.querySelectorAll("#weeklyWeekdayPicker .wd-chip").forEach((chip) => {
      chip.classList.toggle("active", set.has(Number(chip.dataset.wd)));
    });
  }

  function getSelectedWeekdays() {
    return Array.from(document.querySelectorAll("#weeklyWeekdayPicker .wd-chip.active")).map((c) => Number(c.dataset.wd));
  }

  function openWeeklyModal(rule = null) {
    const defDur = state.settings?.default_duration_min ?? 150;
    document.getElementById("weeklyConflictBox").classList.add("hidden");
    populateSubjectSelect("weeklySubject", rule?.subject_id || state.subjects[0]?.id);
    const quickBtns = document.getElementById("weekdayQuickBtns");

    if (rule) {
      document.getElementById("weeklyModalTitle").textContent = "编辑每周周期课";
      document.getElementById("weeklyEditId").value = String(rule.id);
      quickBtns.classList.remove("hidden");
      setSelectedWeekdays(rule.weekdays && rule.weekdays.length ? rule.weekdays : [rule.weekday]);
      document.getElementById("weeklyStart").value = rule.start_time;
      document.getElementById("weeklyDuration").value = String(rule.duration_min);
      document.getElementById("weeklyFrom").value = rule.effective_from || "";
      document.getElementById("weeklyUntil").value = rule.effective_until || "";
      document.getElementById("weeklyLocation").value = rule.location || "";
      document.getElementById("weeklyNote").value = rule.note || "";
    } else {
      document.getElementById("weeklyModalTitle").textContent = "添加每周周期课";
      document.getElementById("weeklyEditId").value = "";
      quickBtns.classList.remove("hidden");
      setSelectedWeekdays([6]);
      document.getElementById("weeklyStart").value = "09:00";
      document.getElementById("weeklyDuration").value = String(defDur);
      document.getElementById("weeklyFrom").value = "";
      document.getElementById("weeklyUntil").value = "";
      document.getElementById("weeklyLocation").value = "";
      document.getElementById("weeklyNote").value = "";
    }
    updateEndPreview("weeklyStart", "weeklyDuration", "weeklyEndPreview");
    document.getElementById("weeklyModal").classList.remove("hidden");
  }

  function renderConflictBox(boxId, payload) {
    const box = document.getElementById(boxId);
    const items = (payload?.conflicts || []).map((c) => `<li>${escapeHtml(c.message)}</li>`).join("");
    box.innerHTML = `<strong>⚠ ${escapeHtml(payload?.error || "存在时间冲突")}</strong><ul>${items}</ul>`;
    box.classList.remove("hidden");
  }

  // -------------------- Event Wiring --------------------

  function bindEvents() {
    // Mobile drawer close button & backdrop click
    document.getElementById("btnCloseDrawer")?.addEventListener("click", closeMobileDrawer);
    document.getElementById("dayDrawerBackdrop")?.addEventListener("click", closeMobileDrawer);

    // View switching
    document.querySelectorAll(".nav-tab").forEach((tab) => {
      tab.addEventListener("click", async () => {
        closeMobileDrawer();
        state.view = tab.dataset.view;
        document.querySelectorAll(".nav-tab").forEach((t) => t.classList.toggle("active", t === tab));
        document.querySelectorAll(".view-panel").forEach((p) => p.classList.toggle("active", p.id === `view-${state.view}`));
        await refreshActiveView();
      });
    });

    // Month nav
    document.getElementById("btnPrevMonth").addEventListener("click", async () => {
      state.currentMonth--;
      if (state.currentMonth < 1) {
        state.currentMonth = 12;
        state.currentYear--;
      }
      await loadMonthView();
    });

    document.getElementById("btnNextMonth").addEventListener("click", async () => {
      state.currentMonth++;
      if (state.currentMonth > 12) {
        state.currentMonth = 1;
        state.currentYear++;
      }
      await loadMonthView();
    });

    document.getElementById("btnTodayMonth").addEventListener("click", async () => {
      const now = new Date();
      state.currentYear = now.getFullYear();
      state.currentMonth = now.getMonth() + 1;
      state.selectedDate = formatDate(now);
      await loadMonthView();
    });

    // Week nav
    document.getElementById("btnPrevWeek").addEventListener("click", async () => {
      state.weekAnchorDate = addDays(state.weekAnchorDate, -7);
      await loadWeekView();
    });

    document.getElementById("btnNextWeek").addEventListener("click", async () => {
      state.weekAnchorDate = addDays(state.weekAnchorDate, 7);
      await loadWeekView();
    });

    document.getElementById("btnTodayWeek").addEventListener("click", async () => {
      state.weekAnchorDate = formatDate(new Date());
      await loadWeekView();
    });

    // Reset shift override
    document.getElementById("btnResetShift").addEventListener("click", async () => {
      await api(`/api/shifts/${state.selectedDate}`, { method: "DELETE" });
      showToast("已恢复为周期默认班次", "success");
      await loadMonthView();
    });

    // Quick add course
    document.getElementById("btnQuickAddCourse").addEventListener("click", () => {
      openCourseModal({ mode: "create", date: state.selectedDate });
    });
    document.getElementById("btnDrawerAddCourse").addEventListener("click", () => {
      openCourseModal({ mode: "create", date: state.selectedDate });
    });
    document.getElementById("btnAddWeeklyRule").addEventListener("click", () => {
      openWeeklyModal(null);
    });

    // Modal close buttons
    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById(btn.dataset.close).classList.add("hidden");
      });
    });

    // Live previews
    ["courseStart", "courseDuration"].forEach((id) => {
      document.getElementById(id).addEventListener("input", () => {
        updateEndPreview("courseStart", "courseDuration", "courseEndPreview");
      });
    });
    ["courseDate", "courseDuration"].forEach((id) => {
      document.getElementById(id).addEventListener("change", refreshModalRecommendations);
    });
    ["weeklyStart", "weeklyDuration"].forEach((id) => {
      document.getElementById(id).addEventListener("input", () => {
        updateEndPreview("weeklyStart", "weeklyDuration", "weeklyEndPreview");
      });
    });

    // Submit single-day course / reschedule
    document.getElementById("courseForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const editId = document.getElementById("courseEditId").value;
      const ruleId = document.getElementById("courseRescheduleRuleId").value;
      const sourceDate = document.getElementById("courseRescheduleSourceDate").value;

      const body = {
        date: document.getElementById("courseDate").value,
        subject_id: document.getElementById("courseSubject").value,
        start_time: document.getElementById("courseStart").value,
        duration_min: Number(document.getElementById("courseDuration").value),
        location: document.getElementById("courseLocation").value,
        note: document.getElementById("courseNote").value
      };

      try {
        if (ruleId) {
          await api(`/api/weekly-rules/${ruleId}/reschedule`, {
            method: "POST",
            body: JSON.stringify({
              source_date: sourceDate,
              target_date: body.date,
              start_time: body.start_time,
              duration_min: body.duration_min,
              note: body.note
            })
          });
          showToast("临时调课成功", "success");
        } else if (editId) {
          await api(`/api/courses/${editId}`, { method: "PUT", body: JSON.stringify(body) });
          showToast("排课已更新", "success");
        } else {
          await api("/api/courses", { method: "POST", body: JSON.stringify(body) });
          showToast("新增排课成功", "success");
        }
        document.getElementById("courseModal").classList.add("hidden");
        await refreshActiveView();
      } catch (err) {
        if (err.status === 409) {
          renderConflictBox("courseConflictBox", err.payload);
        } else {
          showToast(err.message, "error");
        }
      }
    });

    // Weekday multi-select chips & quick presets (works for both create and edit)
    document.querySelectorAll("#weeklyWeekdayPicker .wd-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        chip.classList.toggle("active");
      });
    });
    document.querySelectorAll("#weekdayQuickBtns button[data-wd-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const preset = btn.dataset.wdPreset;
        if (preset === "all") setSelectedWeekdays([1, 2, 3, 4, 5, 6, 0]);
        else if (preset === "workdays") setSelectedWeekdays([1, 2, 3, 4, 5]);
        else if (preset === "weekend") setSelectedWeekdays([6, 0]);
        else if (preset === "clear") setSelectedWeekdays([]);
      });
    });

    // Submit weekly rule
    document.getElementById("weeklyForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const editId = document.getElementById("weeklyEditId").value;
      const weekdays = getSelectedWeekdays();
      if (!weekdays.length) {
        showToast("请至少选择一个上课星期", "error");
        return;
      }
      const baseBody = {
        subject_id: document.getElementById("weeklySubject").value,
        start_time: document.getElementById("weeklyStart").value,
        duration_min: Number(document.getElementById("weeklyDuration").value),
        effective_from: document.getElementById("weeklyFrom").value || null,
        effective_until: document.getElementById("weeklyUntil").value || null,
        location: document.getElementById("weeklyLocation").value,
        note: document.getElementById("weeklyNote").value,
        active: true
      };
      try {
        if (editId) {
          const res = await api(`/api/weekly-rules/${editId}`, {
            method: "PUT",
            body: JSON.stringify({ ...baseBody, weekdays })
          });
          if (res.warnings?.length) {
            showToast("周期课已更新（存在时间重叠/空档不足，已在页面提醒）", "error");
          } else {
            showToast("周期课已更新", "success");
          }
        } else {
          const res = await api("/api/weekly-rules", {
            method: "POST",
            body: JSON.stringify({ ...baseBody, weekdays })
          });
          if (res.warnings?.length) {
            showToast("周期课已添加（存在时间重叠/空档不足，已在页面标红提醒）", "error");
          } else {
            showToast("周期课已添加", "success");
          }
        }
        document.getElementById("weeklyModal").classList.add("hidden");
        await loadWeeklyRules();
      } catch (err) {
        if (err.status === 409) {
          renderConflictBox("weeklyConflictBox", err.payload);
        } else {
          showToast(err.message, "error");
        }
      }
    });

    // Save shift settings
    document.getElementById("btnSaveShiftSettings").addEventListener("click", async () => {
      try {
        await api("/api/settings", {
          method: "PUT",
          body: JSON.stringify({
            cycle_start_date: document.getElementById("cfgCycleStartDate").value,
            cycle_pattern: state.editingCyclePattern
          })
        });
        showToast("排班周期已保存", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Save course settings
    document.getElementById("btnSaveCourseSettings").addEventListener("click", async () => {
      try {
        await api("/api/settings", {
          method: "PUT",
          body: JSON.stringify({
            default_duration_min: Number(document.getElementById("cfgDefaultDuration").value),
            min_gap_min: Number(document.getElementById("cfgMinGap").value),
            day_start_time: document.getElementById("cfgDayStart").value,
            day_end_time: document.getElementById("cfgDayEnd").value
          })
        });
        showToast("排课规则已保存", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Add subject
    document.getElementById("btnAddSubject").addEventListener("click", async () => {
      const name = document.getElementById("newSubjectName").value.trim();
      const color = document.getElementById("newSubjectColor").value;
      if (!name) {
        showToast("请输入科目名称", "error");
        return;
      }
      const palette = hexToLightBg(color);
      await api("/api/subjects", {
        method: "POST",
        body: JSON.stringify({ name, color, bg: palette.bg, border: palette.border })
      });
      document.getElementById("newSubjectName").value = "";
      showToast(`已添加科目「${name}」`, "success");
      await loadSettingsView();
    });

    // Check & apply one-click update
    let updatePollTimer = null;
    async function pollUpdateStatus(prevVer) {
      const box = document.getElementById("updateInfoBox");
      const applyBtn = document.getElementById("btnApplyUpdate");
      try {
        const st = await api("/api/update/status");
        if (st.current_version && prevVer && st.current_version !== prevVer) {
          clearInterval(updatePollTimer);
          box.innerHTML = `<strong style="color:#15803d">✓ 已成功更新至 v${escapeHtml(st.current_version)}，正在刷新页面...</strong>`;
          setTimeout(() => window.location.reload(), 1200);
          return;
        }
        box.textContent = st.message || "正在更新...";
        if (st.status === "failed") {
          clearInterval(updatePollTimer);
          applyBtn.disabled = false;
          showToast(st.message || "更新失败", "error");
        } else if (st.status === "completed") {
          clearInterval(updatePollTimer);
          applyBtn.disabled = false;
        }
      } catch {
        box.textContent = "服务正在重启切换新版本，请稍候...";
      }
    }

    document.getElementById("btnCheckUpdate").addEventListener("click", async () => {
      const box = document.getElementById("updateInfoBox");
      const applyBtn = document.getElementById("btnApplyUpdate");
      const incPre = document.getElementById("chkIncludePrerelease").checked ? "1" : "0";
      const proxyVal = (document.getElementById("cfgUpdateProxy")?.value || "").trim();
      box.textContent = "正在检查 GitHub 最新版本...";
      applyBtn.classList.add("hidden");
      try {
        await api("/api/settings", { method: "PUT", body: JSON.stringify({ update_proxy: proxyVal }) });
        const params = new URLSearchParams({ prerelease: incPre, proxy: proxyVal });
        const res = await api(`/api/update/check?${params.toString()}`);
        document.getElementById("updateCurrentVer").textContent = `v${res.current_version}`;
        const proxyTag = res.proxy_used ? `（经由代理 ${escapeHtml(res.proxy_used)}）` : "";
        if (res.has_update && res.latest) {
          box.innerHTML = `发现新版本 <strong>v${escapeHtml(res.latest.version)}</strong>（${escapeHtml(res.latest.tag)}${res.latest.prerelease ? " · 测试版" : ""}）${proxyTag}`;
          applyBtn.classList.remove("hidden");
          applyBtn.disabled = false;
        } else {
          box.textContent = `当前已是最新版本（v${res.current_version}）${res.proxy_used ? "（经由代理 " + res.proxy_used + "）" : ""}`;
        }
      } catch (err) {
        box.textContent = `检查更新失败：${err.message}`;
      }
    });

    document.getElementById("btnApplyUpdate").addEventListener("click", async () => {
      const applyBtn = document.getElementById("btnApplyUpdate");
      const box = document.getElementById("updateInfoBox");
      const incPre = document.getElementById("chkIncludePrerelease").checked;
      const proxyVal = (document.getElementById("cfgUpdateProxy")?.value || "").trim();
      const prevVer = document.getElementById("updateCurrentVer").textContent.replace(/^v/, "");
      applyBtn.disabled = true;
      box.textContent = "正在启动一键更新...";
      try {
        await api("/api/settings", { method: "PUT", body: JSON.stringify({ update_proxy: proxyVal }) });
        await api("/api/update/apply", {
          method: "POST",
          body: JSON.stringify({ include_prerelease: incPre, proxy: proxyVal })
        });
        if (updatePollTimer) clearInterval(updatePollTimer);
        updatePollTimer = setInterval(() => pollUpdateStatus(prevVer), 2000);
      } catch (err) {
        applyBtn.disabled = false;
        box.textContent = `启动更新失败：${err.message}`;
      }
    });

    // Export / Import
    document.getElementById("btnExportData").addEventListener("click", async () => {
      const data = await api("/api/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `family-schedule-backup-${formatDate(new Date())}.json`;
      a.click();
      URL.revokeObjectURL(url);
      showToast("备份已导出", "success");
    });

    document.getElementById("inputImportData").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const text = await file.text();
        const payload = JSON.parse(text);
        if (!confirm("导入备份将覆盖当前全部排班与排课数据，确定继续吗？")) return;
        await api("/api/import", { method: "POST", body: JSON.stringify(payload) });
        showToast("数据已恢复", "success");
        await refreshActiveView();
      } catch (err) {
        showToast(`导入失败：${err.message}`, "error");
      } finally {
        e.target.value = "";
      }
    });
  }

  // -------------------- Init --------------------

  document.addEventListener("DOMContentLoaded", async () => {
    bindEvents();
    try {
      await loadMonthView();
    } catch (err) {
      showToast(`加载失败：${err.message}`, "error");
    }
  });
})();
