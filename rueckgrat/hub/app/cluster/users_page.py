from __future__ import annotations

from .hub_shell import HubShell


class UsersPage:
    """Renders the Hub Management Users sub-site (/users): the browser version of the hub management tool's user
    commands (user list / create / modify) plus password reset and delete, talking to /api/cluster/users."""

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
"""

    _CONTENT = r"""    <div id="usersMsg" class="msg hidden"></div>

    <div id="usersSummary" class="stat-grid">
      <div class="stat-card"><div class="stat-label">Users</div><div class="stat-value muted">Loading...</div></div>
    </div>

    <section id="createUserSection">
      <h2>Create user</h2>
      <form id="createUserForm">
        <div class="create-grid">
          <label class="field">Username
            <input id="newUsername" autocomplete="off" required>
          </label>
          <label class="field">Password
            <input id="newPassword" type="password" autocomplete="new-password" required>
          </label>
          <button type="submit">Create user</button>
        </div>
        <div class="perm-checks" style="margin-top:.85rem">
          <span class="muted" style="font-size:.82rem">Permissions:</span>
          <label><input type="checkbox" id="newNsfw"> NSFW content</label>
          <label><input type="checkbox" id="newCameras"> Cameras</label>
          <label><input type="checkbox" id="newSurveillance"> Surveillance tool</label>
          <label><input type="checkbox" id="newManage"> Manage surveillance</label>
        </div>
        <p class="muted" style="margin:.6rem 0 0">The surveillance tool includes the cameras, managing the surveillance includes the surveillance tool. A new user gets the default contact, like a signup in the app.</p>
      </form>
    </section>

    <section id="usersSection">
      <h2>Users</h2>
      <div class="table-wrap">
        <table class="users-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>User</th>
              <th>NSFW</th>
              <th>Cameras</th>
              <th>Surveillance</th>
              <th>Manage</th>
              <th>Created (UTC)</th>
              <th></th>
            </tr>
          </thead>
          <tbody id="usersBody"><tr><td colspan="8" class="muted">Loading users...</td></tr></tbody>
        </table>
      </div>
      <p class="muted" style="margin:.75rem 0 0">Changing a permission logs that user out of every app; they log in again with the new access. A password reset logs the user out of their stay-logged-in sessions.</p>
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
    statCard("Total users", users.length) +
    statCard("Camera access", cameras) +
    statCard("Surveillance managers", managers) +
    statCard("NSFW allowed", nsfw);
}

function permCell(u, key, label) {
  return '<td class="perm"><input type="checkbox" data-perm="' + key + '" data-id="' + u.id + '"' +
    (u[key] ? " checked" : "") + ' aria-label="' + label + ' for ' + escapeHtml(u.username) + '"></td>';
}

function renderUsers(data) {
  usersData = data;
  const users = data.users || [];
  renderUsersSummary(users);
  const body = document.getElementById("usersBody");
  if (!users.length) {
    body.innerHTML = '<tr><td colspan="8" class="muted">No users</td></tr>';
    return;
  }
  const last = users.length <= 1;
  body.innerHTML = users.map(u => {
    const deleteTitle = u.is_self ? "You cannot delete your own account" : (last ? "The last user cannot be deleted" : "Delete this user and all of their data");
    let row = '<tr data-user="' + u.id + '">' +
      '<td class="muted">' + u.id + '</td>' +
      '<td>' + escapeHtml(u.username) + (u.is_self ? '<span class="you-tag">(you)</span>' : '') + '</td>' +
      permCell(u, "nsfw_allowed", "NSFW content") +
      permCell(u, "cameras_allowed", "Cameras") +
      permCell(u, "surveillance_allowed", "Surveillance tool") +
      permCell(u, "surveillance_manage_allowed", "Manage surveillance") +
      '<td class="muted">' + escapeHtml(String(u.created_at || "").slice(0, 16).replace("T", " ")) + '</td>' +
      '<td class="actions">' +
        '<button type="button" class="secondary" data-action="password" data-id="' + u.id + '">Reset password</button>' +
        '<button type="button" class="danger" data-action="delete" data-id="' + u.id + '"' +
          ((u.is_self || last) ? ' disabled' : '') + ' title="' + deleteTitle + '">Delete</button>' +
      '</td></tr>';
    if (passwordRowFor === u.id) {
      row += '<tr class="pw-row"><td colspan="8"><form data-pw-form="' + u.id + '">' +
        '<label class="field">New password for ' + escapeHtml(u.username) +
        '<input type="password" autocomplete="new-password" required></label>' +
        '<button type="submit">Set password</button>' +
        '<button type="button" class="secondary" data-action="cancel-password">Cancel</button>' +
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
    if (err.message !== "Unauthorized") showUsersMsg("Could not load users: " + err.message, "err");
  }
}

function findUser(id) {
  return ((usersData && usersData.users) || []).find(u => u.id === id);
}

document.getElementById("createUserForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const username = document.getElementById("newUsername").value.trim();
  const password = document.getElementById("newPassword").value;
  if (!username || !password) { showUsersMsg("Enter a username and a password.", "err"); return; }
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
      }),
    });
    document.getElementById("createUserForm").reset();
    showUsersMsg("Created user " + username + ".", "ok");
    await loadUsers();
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg("Could not create user: " + err.message, "err");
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
    showUsersMsg("Updated permissions of " + (user ? user.username : "user") + ".", "ok");
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg("Could not change permissions: " + err.message, "err");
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
    if (!confirm("Delete user " + user.username + "? Their contacts, conversations and other data are deleted too.")) return;
    try {
      await apiFetch("/api/cluster/users/" + id, { method: "DELETE" });
      showUsersMsg("Deleted user " + user.username + ".", "ok");
    } catch (err) {
      if (err.message !== "Unauthorized") showUsersMsg("Could not delete user: " + err.message, "err");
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
  if (!password) { showUsersMsg("Enter a new password.", "err"); return; }
  try {
    await apiFetch("/api/cluster/users/" + id + "/password", { method: "POST", body: JSON.stringify({ password: password }) });
    passwordRowFor = null;
    showUsersMsg("Password of " + (user ? user.username : "user") + " reset.", "ok");
    await loadUsers();
  } catch (err) {
    if (err.message !== "Unauthorized") showUsersMsg("Could not reset password: " + err.message, "err");
  }
});

window.onHubLogin = loadUsers;
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "") -> str:
        return self._shell.render(
            active="users",
            title="Users",
            cluster_name=cluster_name,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
