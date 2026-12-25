from __future__ import annotations

from .hub_shell import HubShell


class UsersPage:
    """Renders the Hub Management Users sub-site (/users): the browser version of the former hub management tool's user
    commands (user list / create / modify) plus password reset and delete, talking to /api/cluster/users, and
    (#326) the invite commands (invite create / list / modify / remove) in the Invites section, via /api/cluster/invites."""

    _STYLES = r"""
  .stat-grid { display: grid; gap: .9rem; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); margin-bottom: 1.25rem; }
  .stat-card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: .95rem 1.1rem;
  }
  .stat-label { color: var(--muted); font-size: .78rem; text-transform: uppercase; letter-spacing: .04em; margin-bottom: .35rem; }
  .stat-value { font-size: 1.45rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .create-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); align-items: end; }
  .perm-checks { display: flex; flex-wrap: wrap; gap: .4rem 1rem; align-items: center; }
  .perm-checks label { display: inline-flex; align-items: center; gap: .35rem; font-size: .86rem; cursor: pointer; }
  .perm-checks input[type="checkbox"], td.perm input[type="checkbox"] {
    width: 16px;
    height: 16px;
    margin: 0;
    cursor: pointer;
    accent-color: var(--accent);
  }
  td.perm input[type="checkbox"]:disabled { cursor: default; opacity: .6; }
  .table-wrap { overflow-x: auto; }
  table.users-table { width: 100%; border-collapse: collapse; font-size: .88rem; }
  table.users-table th {
    text-align: left;
    color: var(--muted);
    font-weight: 500;
    font-size: .78rem;
    padding: .35rem .5rem;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }
  table.users-table td { padding: .5rem; border-bottom: 1px solid var(--border); vertical-align: middle; }
  table.users-table tr:last-child td { border-bottom: none; }
  table.users-table td.actions { white-space: nowrap; text-align: right; }
  table.users-table td.actions button { padding: .3rem .6rem; font-size: .82rem; margin-left: .3rem; }
  button:disabled { opacity: .45; cursor: not-allowed; }
  .you-tag { color: var(--muted); font-size: .78rem; margin-left: .35rem; }
  tr.pw-row td { background: var(--panel-alt); }
  tr.pw-row form { display: flex; gap: .6rem; flex-wrap: wrap; align-items: end; }
  tr.pw-row input { min-width: 220px; }
  #usersMsg { margin: 0 0 1rem; }
  /* #326 Invites */
  #invitesSection, #createInviteSection { margin-top: 1.25rem; }
  .invite-token {
    margin-top: 1rem;
    padding: .85rem 1rem;
    border: 1px solid var(--accent);
    border-radius: 10px;
    background: var(--panel-alt);
  }
  .invite-token .token-row { display: flex; gap: .6rem; flex-wrap: wrap; align-items: center; margin-top: .4rem; }
  .invite-token code {
    flex: 1 1 260px;
    padding: .4rem .6rem;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: .95rem;
    word-break: break-all;
    user-select: all;
  }
  .invite-token .signup-url { margin: .5rem 0 0; font-size: .82rem; word-break: break-all; }
  .badge {
    display: inline-block;
    padding: .1rem .5rem;
    border: 1px solid var(--border);
    border-radius: 999px;
    font-size: .78rem;
    color: var(--muted);
  }
  .badge.open { color: var(--ok); border-color: #1f5a36; }
  .badge.expired { color: var(--err); border-color: #5c2329; }
"""

    _CONTENT = r"""    <div id="usersMsg" class="msg hidden"></div>

    <div id="usersSummary" class="stat-grid">
      <div class="stat-card"><div class="stat-label">{{i18n:nav.users}}</div><div class="stat-value muted">{{i18n:common.loading}}</div></div>
    </div>

    <section id="createUserSection">
      <h2>{{i18n:users.create_user}}</h2>
      <form id="createUserForm">
        <div class="create-grid">
          <label class="field">{{i18n:auth.username}}
            <input id="newUsername" autocomplete="off" required>
          </label>
          <label class="field">{{i18n:auth.password}}
            <input id="newPassword" type="password" autocomplete="new-password" required>
          </label>
          <button type="submit">{{i18n:users.create_user}}</button>
        </div>
        <div class="perm-checks" style="margin-top:.85rem">
          <span class="muted" style="font-size:.82rem">{{i18n:users.permissions}}</span>
          <label><input type="checkbox" id="newNsfw"> {{i18n:users.perm_nsfw}}</label>
          <label><input type="checkbox" id="newCameras"> {{i18n:users.perm_cameras}}</label>
          <label><input type="checkbox" id="newSurveillance"> {{i18n:users.perm_surveillance}}</label>
          <label><input type="checkbox" id="newManage"> {{i18n:users.perm_manage}}</label>
          <label><input type="checkbox" id="newAdmin"> {{i18n:users.perm_admin}}</label>
        </div>
        <p class="muted" style="margin:.6rem 0 0">{{i18n:users.create_hint}}</p>
      </form>
    </section>

    <section id="usersSection">
      <h2>{{i18n:nav.users}}</h2>
      <div class="table-wrap">
        <table class="users-table">
          <thead>
            <tr>
              <th>{{i18n:users.col_id}}</th>
              <th>{{i18n:users.col_user}}</th>
              <th>{{i18n:users.col_nsfw}}</th>
              <th>{{i18n:users.perm_cameras}}</th>
              <th>{{i18n:users.col_surveillance}}</th>
              <th>{{i18n:users.col_manage}}</th>
              <th>{{i18n:users.col_admin}}</th>
              <th>{{i18n:protocols.col_created}}</th>
              <th></th>
            </tr>
          </thead>
          <tbody id="usersBody"><tr><td colspan="9" class="muted">{{i18n:users.loading_users}}</td></tr></tbody>
        </table>
      </div>
      <p class="muted" style="margin:.75rem 0 0">{{i18n:users.table_hint}}</p>
    </section>

    <section id="createInviteSection">
      <h2>{{i18n:users.create_invite}}</h2>
      <form id="createInviteForm">
        <div class="create-grid">
          <label class="field">{{i18n:users.invite_email}}
            <input id="inviteEmail" type="email" autocomplete="off" placeholder="{{i18n:users.invite_email_placeholder}}">
          </label>
          <label class="field">{{i18n:users.invite_expires}}
            <input id="inviteDays" type="number" min="0" step="any" value="7">
          </label>
          <label class="field">{{i18n:users.invite_max_uses}}
            <input id="inviteMaxUses" type="number" min="1" step="1" value="1">
          </label>
          <button type="submit">{{i18n:users.create_invite}}</button>
        </div>
        <!-- #330 invites are not sent by email (yet); an email only limits who can sign up with the invite -->
        <p class="muted" style="margin:.6rem 0 0">{{i18n:users.invite_email_hint}}</p>
        <div class="perm-checks" style="margin-top:.85rem">
          <span class="muted" style="font-size:.82rem">{{i18n:users.permissions}}</span>
          <label><input type="checkbox" id="inviteNsfw"> {{i18n:users.perm_nsfw}}</label>
          <label><input type="checkbox" id="inviteCameras"> {{i18n:users.perm_cameras}}</label>
          <label><input type="checkbox" id="inviteSurveillance"> {{i18n:users.perm_surveillance}}</label>
          <label><input type="checkbox" id="inviteManage"> {{i18n:users.perm_manage}}</label>
        </div>
      </form>
      <div id="inviteTokenBox" class="invite-token hidden">
        <strong>{{i18n:users.invite_created_prefix}} <span id="inviteTokenId"></span> {{i18n:users.invite_created_suffix}}</strong>
        <div class="token-row">
          <code id="inviteToken"></code>
          <button type="button" class="secondary" id="copyInviteToken">{{i18n:common.copy}}</button>
        </div>
        <p class="signup-url muted">{{i18n:users.signup_link}} <span id="inviteSignupUrl"></span></p>
        <p class="muted" style="margin:.4rem 0 0;font-size:.82rem">{{i18n:users.token_once_hint}}</p>
      </div>
    </section>

    <section id="invitesSection">
      <h2>{{i18n:users.invites}}</h2>
      <div class="table-wrap">
        <table class="users-table">
          <thead>
            <tr>
              <th>{{i18n:users.col_id}}</th>
              <th>{{i18n:users.col_email}}</th>
              <th>{{i18n:users.col_uses}}</th>
              <th>{{i18n:users.col_expires}}</th>
              <th>{{i18n:protocols.col_status}}</th>
              <th>{{i18n:users.col_nsfw}}</th>
              <th>{{i18n:users.perm_cameras}}</th>
              <th>{{i18n:users.col_surveillance}}</th>
              <th>{{i18n:users.col_manage}}</th>
              <th>{{i18n:protocols.col_created}}</th>
              <th></th>
            </tr>
          </thead>
          <tbody id="invitesBody"><tr><td colspan="11" class="muted">{{i18n:users.loading_invites}}</td></tr></tbody>
        </table>
      </div>
      <p class="muted" style="margin:.75rem 0 0">{{i18n:users.invites_hint}}</p>
    </section>
"""

    _SCRIPT = r"""
let usersData = null;
let passwordRowFor = null;

function showUsersMsg(text, kind) {
  const el = document.getElementById("usersMsg");
  el.className = "msg " + (kind || "");
  el.textContent = text || "";
  el.classList.toggle("hidden", !text);
}

function statCard(label, value) {
  return '<div class="stat-card"><div class="stat-label">' + label + '</div><div class="stat-value">' + value + '</div></div>';
}

function renderUsersSummary(users) {
  const cameras = users.filter(u => u.cameras_allowed || u.surveillance_allowed || u.surveillance_manage_allowed).length;
  const managers = users.filter(u => u.surveillance_manage_allowed).length;
  const nsfw = users.filter(u => u.nsfw_allowed).length;
  document.getElementById("usersSummary").innerHTML =
    statCard(tr("users.total_users"), users.length) +
    statCard(tr("users.camera_access"), cameras) +
    statCard(tr("users.surveillance_managers"), managers) +
    statCard(tr("users.nsfw_allowed"), nsfw);
}

function permCell(u, key, label, locked) {
  return '<td class="perm"><input type="checkbox" data-perm="' + key + '" data-id="' + u.id + '"' +
    (u[key] ? " checked" : "") + (locked ? ' disabled title="' + escapeHtml(locked) + '"' : "") +
    ' aria-label="' + escapeHtml(tr("users.perm_for_user", { perm: label, user: u.username })) + '"></td>';
}

function adminLock(u) {
  if (!u.is_admin) return "";
  if (u.is_self) return tr("users.cannot_remove_own_admin");
  return u.admin_count <= 1 ? tr("users.last_admin_lock") : "";
}

function renderUsers(data) {
  usersData = data;
  const users = data.users || [];
  renderUsersSummary(users);
  const body = document.getElementById("usersBody");
  if (!users.length) {
    body.innerHTML = '<tr><td colspan="9" class="muted">' + escapeHtml(tr("users.no_users")) + '</td></tr>';
    return;
  }
  const last = users.length <= 1;
  body.innerHTML = users.map(u => {
    const deleteTitle = u.is_self ? tr("users.cannot_delete_self") : (last ? tr("users.cannot_delete_last") : tr("users.delete_user_title"));
    let row = '<tr data-user="' + u.id + '">' +
      '<td class="muted">' + u.id + '</td>' +
      '<td>' + escapeHtml(u.username) + (u.is_self ? '<span class="you-tag">' + escapeHtml(tr("users.you")) + '</span>' : '') + '</td>' +
      permCell(u, "nsfw_allowed", tr("users.perm_nsfw")) +
      permCell(u, "cameras_allowed", tr("users.perm_cameras")) +
      permCell(u, "surveillance_allowed", tr("users.perm_surveillance")) +
      permCell(u, "surveillance_manage_allowed", tr("users.perm_manage")) +
      permCell(u, "is_admin", tr("users.perm_admin"), adminLock(u)) +
      '<td class="muted">' + escapeHtml(String(u.created_at || "").slice(0, 16).replace("T", " ")) + '</td>' +
      '<td class="actions">' +
        '<button type="button" class="secondary" data-action="password" data-id="' + u.id + '">' + escapeHtml(tr("users.reset_password")) + '</button>' +
        '<button type="button" class="danger" data-action="delete" data-id="' + u.id + '"' +
          ((u.is_self || last) ? ' disabled' : '') + ' title="' + escapeHtml(deleteTitle) + '">' + escapeHtml(tr("common.delete")) + '</button>' +
      '</td></tr>';
    if (passwordRowFor === u.id) {
      row += '<tr class="pw-row"><td colspan="9"><form data-pw-form="' + u.id + '">' +
        '<label class="field">' + escapeHtml(tr("users.new_password_for", { user: u.username })) +
        '<input type="password" autocomplete="new-password" required></label>' +
        '<button type="submit">' + escapeHtml(tr("users.set_password")) + '</button>' +
        '<button type="button" class="secondary" data-action="cancel-password">' + escapeHtml(tr("common.cancel")) + '</button>' +
        '</form></td></tr>';
    }
    return row;
  }).join("");
  const pwInput = body.querySelector('tr.pw-row input');
  if (pwInput) pwInput.focus();
}

async function loadUsers() {
  try {
    const data = await apiFetch("/api/cluster/users");
    showApp();
    renderUsers(data);
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.load_failed", { err: err.message }), "err");
  }
}

function findUser(id) {
  return ((usersData && usersData.users) || []).find(u => u.id === id);
}

document.getElementById("createUserForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const username = document.getElementById("newUsername").value.trim();
  const password = document.getElementById("newPassword").value;
  if (!username || !password) { showUsersMsg(tr("users.enter_username_password"), "err"); return; }
  try {
    await apiFetch("/api/cluster/users", {
      method: "POST",
      body: JSON.stringify({
        username: username,
        password: password,
        nsfw_allowed: document.getElementById("newNsfw").checked,
        cameras_allowed: document.getElementById("newCameras").checked,
        surveillance_allowed: document.getElementById("newSurveillance").checked,
        surveillance_manage_allowed: document.getElementById("newManage").checked,
        is_admin: document.getElementById("newAdmin").checked,
      }),
    });
    document.getElementById("createUserForm").reset();
    showUsersMsg(tr("users.created_user", { user: username }), "ok");
    await loadUsers();
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.create_failed", { err: err.message }), "err");
  }
});

document.getElementById("usersBody").addEventListener("change", async (ev) => {
  const box = ev.target;
  if (!box.matches('input[type="checkbox"][data-perm]')) return;
  const id = Number(box.dataset.id);
  const user = findUser(id);
  const change = {};
  change[box.dataset.perm] = box.checked;
  try {
    await apiFetch("/api/cluster/users/" + id + "/permissions", { method: "PUT", body: JSON.stringify(change) });
    showUsersMsg(tr("users.permissions_updated", { user: user ? user.username : tr("users.user_fallback") }), "ok");
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.permissions_failed", { err: err.message }), "err");
  }
  await loadUsers();
});

document.getElementById("usersBody").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  if (action === "cancel-password") {
    passwordRowFor = null;
    renderUsers(usersData);
    return;
  }
  const id = Number(btn.dataset.id);
  const user = findUser(id);
  if (action === "password") {
    passwordRowFor = (passwordRowFor === id) ? null : id;
    renderUsers(usersData);
  } else if (action === "delete" && user) {
    if (!confirm(tr("users.confirm_delete", { user: user.username }))) return;
    try {
      await apiFetch("/api/cluster/users/" + id, { method: "DELETE" });
      showUsersMsg(tr("users.deleted_user", { user: user.username }), "ok");
    } catch (err) {
      if (err.message !== "Unauthorized") showUsersMsg(tr("users.delete_failed", { err: err.message }), "err");
    }
    await loadUsers();
  }
});

document.getElementById("usersBody").addEventListener("submit", async (ev) => {
  const form = ev.target.closest("form[data-pw-form]");
  if (!form) return;
  ev.preventDefault();
  const id = Number(form.dataset.pwForm);
  const user = findUser(id);
  const password = form.querySelector("input").value;
  if (!password) { showUsersMsg(tr("users.enter_new_password"), "err"); return; }
  try {
    await apiFetch("/api/cluster/users/" + id + "/password", { method: "POST", body: JSON.stringify({ password: password }) });
    passwordRowFor = null;
    showUsersMsg(tr("users.password_reset", { user: user ? user.username : tr("users.user_fallback") }), "ok");
    await loadUsers();
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.password_reset_failed", { err: err.message }), "err");
  }
});

// #326 Invites: the former hub management tool's invite create / list / modify / remove
let invitesData = null;
const INVITE_PERMS = [
  ["allow_nsfw", tr("users.perm_nsfw")],
  ["allow_cameras", tr("users.perm_cameras")],
  ["allow_surveillance", tr("users.perm_surveillance")],
  ["allow_surveillance_manage", tr("users.perm_manage")],
];

function utcText(value) {
  return escapeHtml(String(value || "").slice(0, 16).replace("T", " "));
}

function invitePermCell(inv, key, label) {
  return '<td class="perm"><input type="checkbox" data-invite-perm="' + key + '" data-id="' + inv.id + '"' +
    (inv[key] ? " checked" : "") + ' aria-label="' + escapeHtml(tr("users.perm_for_invite", { perm: label, id: inv.id })) + '"></td>';
}

function inviteStatusText(status) {
  const keys = { open: "users.invite_open", expired: "users.invite_expired", used: "users.invite_used" };
  return keys[status] ? tr(keys[status]) : status;
}

function renderInvites(data) {
  invitesData = data;
  const invites = data.invites || [];
  const body = document.getElementById("invitesBody");
  if (!invites.length) {
    body.innerHTML = '<tr><td colspan="11" class="muted">' + escapeHtml(tr("users.no_invites")) + '</td></tr>';
    return;
  }
  body.innerHTML = invites.map(inv => {
    const status = String(inv.status || "");
    return '<tr data-invite="' + inv.id + '">' +
      '<td class="muted">' + inv.id + '</td>' +
      '<td>' + (inv.email ? escapeHtml(inv.email) : '<span class="muted">' + escapeHtml(tr("users.any_email")) + '</span>') + '</td>' +
      '<td>' + inv.uses + '/' + inv.max_uses + '</td>' +
      '<td class="muted">' + (inv.expires_at ? utcText(inv.expires_at) : escapeHtml(tr("users.never"))) + '</td>' +
      '<td><span class="badge ' + escapeHtml(status) + '">' + escapeHtml(inviteStatusText(status)) + '</span></td>' +
      INVITE_PERMS.map(([key, label]) => invitePermCell(inv, key, label)).join("") +
      '<td class="muted">' + utcText(inv.created_at) + '</td>' +
      '<td class="actions"><button type="button" class="danger" data-invite-action="remove" data-id="' + inv.id + '">' + escapeHtml(tr("users.remove")) + '</button></td>' +
      '</tr>';
  }).join("");
}

async function loadInvites() {
  try {
    renderInvites(await apiFetch("/api/cluster/invites"));
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.invites_load_failed", { err: err.message }), "err");
  }
}

function findInvite(id) {
  return ((invitesData && invitesData.invites) || []).find(inv => inv.id === id);
}

document.getElementById("createInviteForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const daysText = document.getElementById("inviteDays").value.trim();
  const usesText = document.getElementById("inviteMaxUses").value.trim();
  const days = daysText === "" ? 7 : Number(daysText);
  const maxUses = usesText === "" ? 1 : Number(usesText);
  if (!(days >= 0)) { showUsersMsg(tr("users.days_invalid"), "err"); return; }
  if (!(maxUses >= 1)) { showUsersMsg(tr("users.max_uses_invalid"), "err"); return; }
  try {
    const inv = await apiFetch("/api/cluster/invites", {
      method: "POST",
      body: JSON.stringify({
        email: document.getElementById("inviteEmail").value.trim() || null,
        days: days,
        max_uses: maxUses,
        allow_nsfw: document.getElementById("inviteNsfw").checked,
        allow_cameras: document.getElementById("inviteCameras").checked,
        allow_surveillance: document.getElementById("inviteSurveillance").checked,
        allow_surveillance_manage: document.getElementById("inviteManage").checked,
      }),
    });
    document.getElementById("createInviteForm").reset();
    document.getElementById("inviteTokenId").textContent = "#" + inv.id;
    document.getElementById("inviteToken").textContent = inv.token || "";
    document.getElementById("inviteSignupUrl").textContent = inv.signup_url || "";
    document.getElementById("inviteTokenBox").classList.remove("hidden");
    showUsersMsg(tr("users.invite_created", { id: inv.id }), "ok");
    await loadInvites();
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.invite_create_failed", { err: err.message }), "err");
  }
});

document.getElementById("copyInviteToken").addEventListener("click", async () => {
  const token = document.getElementById("inviteToken").textContent;
  try {
    await navigator.clipboard.writeText(token);
    showUsersMsg(tr("users.invite_token_copied"), "ok");
  } catch (_) {
    // no clipboard access (e.g. plain http): select the token so it can be copied by hand
    const range = document.createRange();
    range.selectNodeContents(document.getElementById("inviteToken"));
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    showUsersMsg(tr("users.invite_token_selected"), "ok");
  }
});

document.getElementById("invitesBody").addEventListener("change", async (ev) => {
  const box = ev.target;
  if (!box.matches('input[type="checkbox"][data-invite-perm]')) return;
  const id = Number(box.dataset.id);
  const change = {};
  change[box.dataset.invitePerm] = box.checked;
  try {
    await apiFetch("/api/cluster/invites/" + id + "/permissions", { method: "PUT", body: JSON.stringify(change) });
    showUsersMsg(tr("users.invite_permissions_updated", { id: id }), "ok");
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.invite_permissions_failed", { err: err.message }), "err");
  }
  await loadInvites();
});

document.getElementById("invitesBody").addEventListener("click", async (ev) => {
  const btn = ev.target.closest('button[data-invite-action="remove"]');
  if (!btn) return;
  const id = Number(btn.dataset.id);
  const inv = findInvite(id);
  if (!confirm(inv && inv.email ? tr("users.confirm_remove_invite_for", { id: id, email: inv.email }) : tr("users.confirm_remove_invite", { id: id }))) return;
  try {
    await apiFetch("/api/cluster/invites/" + id, { method: "DELETE" });
    showUsersMsg(tr("users.invite_removed", { id: id }), "ok");
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg(tr("users.invite_remove_failed", { err: err.message }), "err");
  }
  await loadInvites();
});

window.onHubLogin = () => { loadUsers(); loadInvites(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="users",
            title="Users",
            title_key="nav.users",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
