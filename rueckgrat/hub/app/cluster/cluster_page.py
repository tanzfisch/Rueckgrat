from __future__ import annotations

from .hub_shell import HubShell


class ClusterPage:
    """Renders the Hub Cluster / Nodes management sub-site inside the shared Hub Management shell."""

    _CONTENT = r"""    <div class="tabs" role="tablist">
      <button id="tabNodesBtn" class="active" type="button" role="tab" onclick="showTab('nodes')">{{i18n:cluster.tab_nodes}}</button>
      <button id="tabAdvancedBtn" type="button" role="tab" onclick="showTab('advanced')">{{i18n:cluster.tab_advanced}}</button>
    </div>

    <div id="tabAdvanced" class="hidden">
    <section>
      <h2>{{i18n:cluster.settings_title}}</h2>
      <form id="settingsForm">
        <div class="grid">
          <label class="field field-source">{{i18n:cluster.source_url}}
            <div class="row source-picker-row">
              <input id="setSourceUrl" placeholder="https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/master.tar.gz">
              <select id="setSourceBranch" class="source-branch-picker" data-source-input="setSourceUrl" aria-label="{{i18n:cluster.branch_picker}}" disabled><option value="">{{i18n:cluster.branch_picker}}</option></select>
            </div>
            <span class="muted source-branch-hint hidden">{{i18n:cluster.branch_picker_unavailable}}</span>
          </label>
          <label class="field"><span class="field-label-line">{{i18n:cluster.local_source_node}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.local_source_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.local_source_help}}</span></button></span>
            <select id="setLocalSourceNodeId"></select>
          </label>
          <label class="field"><span class="field-label-line">{{i18n:cluster.local_source_dir}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.local_source_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.local_source_help}}</span></button></span>
            <div class="row" style="gap:.4rem;align-items:center">
              <input id="setLocalSourceDir" placeholder="/path/to/Rueckgrat" style="flex:1">
              <button id="clearLocalSourceBtn" type="button" class="secondary hidden" onclick="clearLocalSourceDir()">{{i18n:common.clear}}</button>
            </div>
          </label>
        </div>
        <div id="localSourceBadge" class="msg ok hidden" style="margin-top:.5rem"></div>
        <details class="adv-group">
          <summary>{{i18n:cluster.group_hub_access}}</summary>
          <div class="adv-grid adv-grid-access">
            <label class="field">{{i18n:cluster.signup_mode}}
              <select id="advSignupMode">
                <option value="open">{{i18n:common.opt_open}}</option>
                <option value="invite">{{i18n:common.opt_invite}}</option>
              </select>
            </label>
            <label class="field">{{i18n:cluster.hub_port}}
              <input id="advHubPort" type="number" min="1" max="65535" placeholder="14223">
            </label>
            <label class="field">{{i18n:cluster.hub_docs}}
              <select id="advHubDocs">
                <option value="false">{{i18n:common.opt_false}}</option>
                <option value="true">{{i18n:common.opt_true}}</option>
              </select>
            </label>
            <label class="field field-span2">{{i18n:cluster.fetch_allow}}
              <input id="advHubFetchAllow" placeholder="{{i18n:cluster.fetch_allow_placeholder}}" title="{{i18n:cluster.fetch_allow_title}}">
            </label>
            <label class="field">{{i18n:cluster.hf_token}}
              <input id="advHfToken" type="password" autocomplete="new-password" placeholder="{{i18n:cluster.hf_token_placeholder}}">
            </label>
          </div>
          <div class="adv-check">
            <label class="adv-check-row" for="advAllowInternetHubManager">
              <input id="advAllowInternetHubManager" type="checkbox">
              <span>{{i18n:cluster.allow_internet_hub_mgr}}</span> <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.allow_internet_hub_mgr_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.allow_internet_hub_mgr_help}}</span></button>
              <span id="internetHubManagerMsg" class="msg autosave-msg" style="margin:0"></span>
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_https}}</summary>
          <div class="adv-grid">
            <label class="field">{{i18n:cluster.caddy_https_proxy}}
              <select id="advCaddyEnabled">
                <option value="true">{{i18n:common.opt_true}}</option>
                <option value="false">{{i18n:common.opt_false}}</option>
              </select>
            </label>
            <label class="field">{{i18n:cluster.caddy_https_port}}
              <input id="advCaddyHttpsPort" type="number" min="1" max="65535" placeholder="443">
            </label>
            <label class="field">{{i18n:cluster.caddy_http_port}}
              <input id="advCaddyHttpPort" type="number" min="1" max="65535" placeholder="80">
            </label>
            <label class="field">{{i18n:cluster.hub_hostname}}
              <input id="advCaddyHost" placeholder="rueckgrat.hub">
            </label>
            <label class="field" style="grid-column:1 / -1">{{i18n:cluster.caddy_extra_hosts}}
              <input id="advCaddyExtraHosts" placeholder="{{i18n:cluster.caddy_extra_hosts_placeholder}}">
            </label>
            <label class="field" style="grid-column:1 / -1">{{i18n:cluster.caddy_fingerprint}}
              <input id="advCaddyFingerprint" readonly placeholder="{{i18n:cluster.caddy_fingerprint_placeholder}}">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_maint_tasks}}</summary>
          <div class="adv-grid">
            <label class="field">{{i18n:cluster.maint_start}}
              <input id="advMaintStart" placeholder="02:00">
            </label>
            <label class="field">{{i18n:cluster.maint_end}}
              <input id="advMaintEnd" placeholder="05:00">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.maint_batch}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.maint_batch_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.maint_batch_help}}</span></button></span>
              <input id="advMaintBatch" type="number" min="1" placeholder="50">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.maint_interval}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.maint_daytime_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.maint_daytime_help}}</span></button></span>
              <input id="advMaintInterval" type="number" min="0" placeholder="15">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.maint_small_batch}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.maint_daytime_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.maint_daytime_help}}</span></button></span>
              <input id="advMaintSmallBatch" type="number" min="1" placeholder="10">
            </label>
            <label class="field">{{i18n:cluster.tasks_max}}
              <input id="advTasksMax" type="number" min="1" placeholder="20">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.tasks_min_interval}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.tasks_min_interval_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.tasks_min_interval_help}}</span></button></span>
              <input id="advTasksMinInterval" type="number" min="1" placeholder="15">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_file_sharing}}</summary>
          <div class="adv-grid">
            <label class="field"><span class="field-label-line">{{i18n:cluster.file_share_kind}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.file_share_kind_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.file_share_kind_help}}</span></button></span>
              <select id="advFileShare">
                <option value="none">{{i18n:common.opt_none}}</option>
                <option value="webdav">webdav</option>
                <option value="smb">smb</option>
              </select>
            </label>
            <label class="field">{{i18n:cluster.smb_port}}
              <input id="advSmbPort" type="number" min="1" max="65535" placeholder="445">
            </label>
            <label class="field" style="grid-column:1 / -1">{{i18n:cluster.file_share_exclude}}
              <input id="advFileShareExclude" placeholder=".venv,venv,__pycache__,node_modules,...">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_jobs}}</summary>
          <div class="adv-grid">
            <label class="field"><span class="field-label-line">{{i18n:cluster.job_max_calls}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.job_limits_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.job_limits_help}}</span></button></span>
              <input id="advJobCalls" type="number" min="1" placeholder="1000">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.job_max_minutes}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.job_limits_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.job_limits_help}}</span></button></span>
              <input id="advJobMinutes" type="number" min="1" placeholder="480">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.job_json_mode}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.job_json_mode_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.job_json_mode_help}}</span></button></span>
              <select id="advJobJson">
                <option value="true">{{i18n:cluster.job_json_true}}</option>
                <option value="false">{{i18n:common.opt_false}}</option>
              </select>
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_sandbox}}</summary>
          <div class="adv-grid">
            <label class="field"><span class="field-label-line">{{i18n:cluster.sandbox_runtime}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.sandbox_runtime_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.sandbox_runtime_help}}</span></button></span>
              <input id="advSandboxRuntime" placeholder="runsc">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.sandbox_idle}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.sandbox_idle_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.sandbox_idle_help}}</span></button></span>
              <input id="advSandboxIdle" type="number" min="1" placeholder="1440">
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.sandbox_backup_mb}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.sandbox_backup_mb_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.sandbox_backup_mb_help}}</span></button></span>
              <input id="advSandboxBackupMb" type="number" min="0" placeholder="0">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_indexing}}</summary>
          <div class="adv-grid">
            <label class="field">{{i18n:cluster.index_max_kb}}
              <input id="advIndexMaxKb" type="number" min="1" placeholder="256" title="{{i18n:cluster.index_max_kb_title}}">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_cameras}}</summary>
          <div class="adv-grid">
            <label class="field"><span class="field-label-line">{{i18n:cluster.camera_detection}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.camera_detection_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.camera_detection_help}}</span></button></span>
              <select id="advCamDetection">
                <option value="true">{{i18n:common.opt_true}}</option>
                <option value="false">{{i18n:common.opt_false}}</option>
              </select>
            </label>
            <label class="field"><span class="field-label-line">{{i18n:cluster.go2rtc_port}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.go2rtc_port_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.go2rtc_port_help}}</span></button></span>
              <input id="advGo2rtcPort" type="number" min="1" max="65535" placeholder="1984">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>{{i18n:cluster.group_storage}}</summary>
          <div class="storage-limits">
            <div class="storage-limits-head" aria-hidden="true">
              <span></span>
              <span>{{i18n:cluster.storage_col_days}}</span>
              <span>{{i18n:cluster.storage_col_mb}}</span>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_camera}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_camera_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_camera_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorCamDays" type="number" min="0" placeholder="14">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorCamMb" type="number" min="0" placeholder="20480">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_chats}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_chats_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_chats_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorChatsDays" type="number" min="0" placeholder="365">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorChatsMb" type="number" min="0" placeholder="10240">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_transcripts}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_transcripts_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_transcripts_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorTranscriptsDays" type="number" min="0" placeholder="365">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorTranscriptsMb" type="number" min="0" placeholder="2048">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_analytics}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_analytics_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_analytics_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorAnalyticsDays" type="number" min="0" placeholder="90">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorAnalyticsMb" type="number" min="0" placeholder="200">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_calendar}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_calendar_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_calendar_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorCalendarDays" type="number" min="0" placeholder="90">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorCalendarMb" type="number" min="0" placeholder="50">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_memories}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_memories_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_memories_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorMemoriesDays" type="number" min="0" placeholder="3650">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorMemoriesMb" type="number" min="0" placeholder="500">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_sandbox}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_sandbox_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_sandbox_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorSandboxDays" type="number" min="0" placeholder="30">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorSandboxMb" type="number" min="0" placeholder="5120">
              </label>
            </div>
            <div class="storage-limits-row">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_map_tiles}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_map_tiles_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_map_tiles_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_days}}</span>
                <input id="advStorMapTilesDays" type="number" min="0" placeholder="30">
              </label>
              <label class="field"><span class="storage-limits-label">{{i18n:cluster.storage_col_mb}}</span>
                <input id="advStorMapTilesMb" type="number" min="0" placeholder="500">
              </label>
            </div>
            <div class="storage-limits-row storage-limits-warn">
              <span class="storage-limits-topic field-label-line">{{i18n:cluster.storage_row_warn}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.storage_warn_help}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.storage_warn_help}}</span></button></span>
              <label class="field"><span class="storage-limits-label storage-limits-unit">{{i18n:cluster.storage_warn_pct}}</span>
                <input id="advStorWarnPct" type="number" min="0" max="100" placeholder="10">
              </label>
              <label class="field"><span class="storage-limits-label storage-limits-unit">{{i18n:cluster.storage_warn_gb}}</span>
                <input id="advStorWarnGb" type="number" min="0" placeholder="20">
              </label>
            </div>
          </div>
        </details>

        <div class="row" style="margin-top:.9rem">
          <span id="settingsMsg" class="msg autosave-msg" style="margin:0"></span>
        </div>
      </form>
    </section>
    </div>

    <div id="tabNodes">
    <section>
      <h2>{{i18n:cluster.add_nodes_title}}</h2>
      <form id="probeForm" class="row" style="margin-bottom:.9rem">
        <input id="probeUrl" style="flex:1;min-width:240px" placeholder="{{i18n:cluster.probe_placeholder}}" required>
        <button type="submit" class="secondary">{{i18n:cluster.probe_host}}</button>
        <button type="button" id="searchExistingBtn" class="secondary">{{i18n:cluster.search_existing}}</button>
      </form>
      <div id="probeResult"></div>
      <div id="peersList"><p class="muted">{{i18n:cluster.no_unpaired}}</p></div>
      <div id="existingPeersList"></div>
      <div id="pairMsg" class="msg"></div>
    </section>

    <section id="setupSection">
      <h2>{{i18n:cluster.setup_title}}</h2>
      <p class="muted setup-intro">{{i18n:cluster.setup_intro}}</p>
      <div class="row" style="gap:.5rem;align-items:flex-end;margin-bottom:.9rem">
        <label class="field">{{i18n:cluster.cluster_name}}
          <input id="setClusterName" placeholder="production">
        </label>
        <span id="clusterNameMsg" class="msg autosave-msg" style="margin:0"></span>
      </div>
      <div id="setupFeatures"><p class="muted">{{i18n:cluster.loading_features}}</p></div>
      <div id="setupNomad" class="nomad-setup" style="margin-top:.9rem;padding:.7rem .9rem;border:1px solid var(--border, #334155);border-radius:8px">
        <div class="row" style="gap:.5rem;align-items:center">
          <input type="checkbox" id="nomadEnabled" style="width:auto">
          <label for="nomadEnabled" style="font-weight:600">{{i18n:cluster.nomad_title}}</label> <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.nomad_desc}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.nomad_desc}}</span></button>
        </div>
        <div id="nomadFields" class="nomad-fields hidden">
          <label class="field nomad-url-field">{{i18n:cluster.nomad_url}}
            <input id="nomadUrl" placeholder="{{i18n:cluster.nomad_url_placeholder}}">
          </label>
          <label class="field nomad-port-field">{{i18n:cluster.meili_port}}
            <input id="nomadMeiliPort" type="number" min="1" max="65535" placeholder="8600">
          </label>
          <div class="field" style="grid-column:1 / -1"><span id="nomadResolved" class="muted" style="font-size:.85rem"></span></div>
        </div>
      </div>
      <div id="setupCloudflare" class="nomad-setup" style="margin-top:.9rem;padding:.7rem .9rem;border:1px solid var(--border, #334155);border-radius:8px">
        <div class="row" style="gap:.5rem;align-items:center">
          <input type="checkbox" id="advCfEnabled" style="width:auto">
          <label for="advCfEnabled" style="font-weight:600">{{i18n:cluster.cloudflare_title}}</label> <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.cloudflare_desc}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.cloudflare_desc}}</span></button>
        </div>
        <div id="cfFields" class="nomad-fields hidden">
          <label class="field cf-host-field">{{i18n:cluster.public_hostname}}
            <input id="advCfHostname" placeholder="{{i18n:cluster.public_hostname_placeholder}}">
          </label>
          <label class="field cf-addr-field">{{i18n:cluster.run_on_node}}
            <select id="advCfNodeId"><option value="">{{i18n:cluster.hub_option}}</option></select>
          </label>
          <label class="field cf-token-field">{{i18n:cluster.tunnel_token}}
            <input id="advCfToken" type="password" autocomplete="new-password" placeholder="{{i18n:cluster.tunnel_token_placeholder}}">
          </label>
        </div>
      </div>
      <div id="setupMatrix" class="nomad-setup" style="margin-top:.9rem;padding:.7rem .9rem;border:1px solid var(--border, #334155);border-radius:8px">
        <div class="row" style="gap:.5rem;align-items:center">
          <input type="checkbox" id="matrixEnabled" style="width:auto">
          <label for="matrixEnabled" style="font-weight:600">{{i18n:cluster.matrix_title}}</label> <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.matrix_desc}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.matrix_desc}}</span></button>
        </div>
        <div id="matrixFields" class="nomad-fields">
          <label class="field matrix-name-field">{{i18n:cluster.matrix_server_name}}
            <input id="matrixServerName" placeholder="rueckgrat.local">
          </label>
          <label class="field nomad-port-field">{{i18n:cluster.matrix_port}}
            <input id="matrixPort" type="number" min="1" max="65535" placeholder="6167">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.matrix_homeserver_url}}
            <input id="matrixHomeserver" placeholder="{{i18n:cluster.matrix_homeserver_placeholder}}">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.matrix_user}}
            <input id="matrixUser" autocomplete="off" placeholder="rueckgrat">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.matrix_password}}
            <input id="matrixPassword" type="password" autocomplete="new-password">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.matrix_access_token}}
            <input id="matrixAccessToken" type="password" autocomplete="new-password" placeholder="{{i18n:cluster.matrix_access_token_placeholder}}">
          </label>
          <label class="field" style="grid-column:1 / -1">{{i18n:cluster.matrix_allowed_users}}
            <input id="matrixAllowedUsers" autocomplete="off" placeholder="{{i18n:cluster.matrix_allowed_users_placeholder}}">
          </label>
          <div class="field" style="grid-column:1 / -1"><span id="matrixInfo" class="muted" style="font-size:.85rem"></span></div>
          <div class="field" style="grid-column:1 / -1"><span id="matrixStatus" class="muted" style="font-size:.85rem"></span></div>
        </div>
      </div>
      <div id="setupProtonmail" class="nomad-setup" style="margin-top:.9rem;padding:.7rem .9rem;border:1px solid var(--border, #334155);border-radius:8px">
        <div class="row" style="gap:.5rem;align-items:center">
          <input type="checkbox" id="protonmailEnabled" style="width:auto">
          <label for="protonmailEnabled" style="font-weight:600">{{i18n:cluster.protonmail_title}}</label> <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:cluster.protonmail_desc}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:cluster.protonmail_desc}}</span></button>
        </div>
        <div id="protonmailFields" class="nomad-fields">
          <label class="field nomad-port-field">{{i18n:cluster.protonmail_imap_port}}
            <input id="protonmailImapPort" type="number" min="1" max="65535" placeholder="1143">
          </label>
          <label class="field nomad-port-field">{{i18n:cluster.protonmail_smtp_port}}
            <input id="protonmailSmtpPort" type="number" min="1" max="65535" placeholder="1025">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.protonmail_hub_address}}
            <input id="protonmailHubAddress" type="email" autocomplete="off" placeholder="{{i18n:cluster.protonmail_hub_address_placeholder}}">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.protonmail_hub_password}}
            <input id="protonmailHubPassword" type="password" autocomplete="new-password">
          </label>
          <label class="field matrix-name-field">{{i18n:cluster.protonmail_alert_recipient}}
            <input id="protonmailAlertRecipient" type="email" autocomplete="off" placeholder="{{i18n:cluster.protonmail_alert_recipient_placeholder}}">
          </label>
          <div class="field" style="grid-column:1 / -1"><span id="protonmailInfo" class="muted" style="font-size:.85rem"></span></div>
          <div class="field" style="grid-column:1 / -1"><span id="protonmailStatus" class="muted" style="font-size:.85rem"></span></div>
        </div>
      </div>
      <div class="row" style="margin-top:.9rem">
        <button id="setupSuggestBtn" type="button" class="secondary">{{i18n:cluster.auto_suggest}}</button>
        <button id="setupApplyBtn" type="button">{{i18n:dash.apply_deploy}}</button>
        <span id="setupMsg" class="msg" style="margin:0"></span>
      </div>
      <div id="hfTokenNotice" class="msg hidden" style="margin-top:.6rem;color:#eab308"></div>
    </section>

    <section>
      <div class="node-head" style="margin-bottom:.8rem">
        <h2 style="margin:0">{{i18n:dash.paired_nodes}}</h2>
        <button id="refreshBtn" type="button" class="secondary">{{i18n:common.refresh}}</button>
      </div>
      <div id="nodesList"><p class="muted">{{i18n:dash.loading_nodes}}</p></div>
    </section>

    <section id="backupSection">
      <h2>{{i18n:cluster.backup_title}}</h2>
      <p class="muted">{{i18n:cluster.backup_desc}}</p>
      <div class="row" style="gap:.6rem;align-items:center">
        <button id="exportSettingsBtn" type="button" class="secondary">{{i18n:cluster.export_settings}}</button>
        <label class="row" style="gap:.4rem;margin:0"><input id="exportIncludeSecrets" type="checkbox" style="width:auto"> {{i18n:cluster.include_secrets}}</label>
        <button id="importSettingsBtn" type="button" class="secondary">{{i18n:cluster.import_settings}}</button>
        <input id="importSettingsFile" type="file" accept=".json,application/json" class="hidden">
      </div>
      <div id="backupMsg" class="msg"></div>
    </section>
    </div>
"""

    _SCRIPT = r"""function fmtHardware(hw) {
  if (!hw || !Object.keys(hw).length) return tr("cluster.hw_pending");
  const parts = [];
  if (hw.cpu_cores) parts.push(tr("cluster.hw_cpu", { count: hw.cpu_cores }));
  const ramMb = hw.ram_total_mb || hw.memory_total_mb || 0;
  if (ramMb) parts.push(tr("cluster.hw_ram", { gb: (ramMb / 1024).toFixed(1) }));
  const diskFreeGb = hw.disk_free_gb || (hw.disk_free_mb ? hw.disk_free_mb / 1024 : 0);
  if (diskFreeGb) parts.push(tr("cluster.hw_disk_free", { gb: Math.round(diskFreeGb) }));
  if (Array.isArray(hw.gpus) && hw.gpus.length) {
    parts.push(hw.gpus.map(g => {
      const vramMb = g.vram_total_mb || g.vram_mb || 0;
      return g.name + (vramMb ? " (" + Math.round(vramMb / 1024) + " GB)" : "");
    }).join(", "));
  }
  return parts.join(" · ") || tr("cluster.hw_none");
}


function showTab(name) {
  const advanced = name === "advanced";
  document.getElementById("tabNodes").classList.toggle("hidden", advanced);
  document.getElementById("tabAdvanced").classList.toggle("hidden", !advanced);
  document.getElementById("tabNodesBtn").classList.toggle("active", !advanced);
  document.getElementById("tabAdvancedBtn").classList.toggle("active", advanced);
}

let settingsDirty = false;
let clusterNameDirty = false;
// subtle inline auto-save feedback: "Saving…" -> "Saved", which fades out; errors stay until the next save
const autosaveFadeTimers = new Map();
function showAutosaveMsg(msgId, text, kind) {
  const msg = document.getElementById(msgId);
  if (!msg) return;
  clearTimeout(autosaveFadeTimers.get(msgId));
  msg.classList.remove("faded");
  msg.className = "msg autosave-msg" + (kind ? " " + kind : "");
  msg.textContent = text || "";
  if (kind === "ok") {
    autosaveFadeTimers.set(msgId, setTimeout(() => { msg.classList.add("faded"); }, 2000));
  }
}

// one save per kind at a time; the latest requested save runs once more afterwards so the last edit wins
const autosaveJobs = new Map();
function queueAutosave(key, fn) {
  const running = autosaveJobs.get(key);
  const job = (running ? running.catch(() => false) : Promise.resolve()).then(fn);
  const tracked = job.finally(() => { if (autosaveJobs.get(key) === tracked) autosaveJobs.delete(key); });
  autosaveJobs.set(key, tracked);
  return tracked;
}
async function flushAutosaves() {
  await Promise.all(Array.from(autosaveJobs.values()).map(j => j.catch(() => false)));
}

async function putDeferredSettings(body) {
  return apiFetch("/api/cluster/settings", {
    method: "PUT",
    body: JSON.stringify(Object.assign({ defer_deploy: true }, body)),
  });
}

document.getElementById("setClusterName").addEventListener("input", () => { clusterNameDirty = true; });
document.getElementById("setClusterName").addEventListener("change", () => { saveClusterName(); });
document.getElementById("setClusterName").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); saveClusterName(); } });

function saveClusterName() {
  return queueAutosave("clusterName", doSaveClusterName);
}

async function doSaveClusterName() {
  const name = document.getElementById("setClusterName").value.trim();
  if (!clusterNameDirty) return true;
  showAutosaveMsg("clusterNameMsg", tr("common.saving"), "");
  try {
    const saved = await putDeferredSettings({ cluster_name: name });
    clusterNameDirty = false;
    const cname = (saved && saved.cluster_name) || name;
    document.getElementById("headerCluster").textContent = cname ? ("\u00b7 " + cname) : "";
    document.title = cname ? ("R\u00fcckgrat \u00b7 Cluster (" + cname + ")") : "R\u00fcckgrat \u00b7 Cluster";
    showAutosaveMsg("clusterNameMsg", tr("common.saved"), "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("clusterNameMsg", err.message, "err");
    return false;
  }
}

async function updateAgents(nodeId) {
  if (!nodeId && !confirm(tr("dash.confirm_update_agents"))) return;
  try {
    const res = await apiFetch("/api/cluster/agents/update", {
      method: "POST",
      body: JSON.stringify(nodeId ? { node_id: nodeId } : {}),
    });
    const nodes = res.nodes || [];
    const text = nodes.length
      ? tr("cluster.agent_update_queued", { version: nodes[0].version, nodes: nodes.map(n => n.hostname || n.node_id).join(", ") })
      : tr("cluster.no_nodes_to_update");
    alert(text);
  } catch (err) {
    alert(tr("cluster.agent_update_failed", { err: err.message }));
  }
}
let hfTokenSet = false;

function jumpToHfToken(e) {
  if (e) e.preventDefault();
  showTab("advanced");
  const input = document.getElementById("advHfToken");
  if (!input) return;
  const grp = input.closest("details.adv-group");
  if (grp) grp.open = true;
  input.scrollIntoView({ behavior: "smooth", block: "center" });
  input.focus();
}

function updateHfTokenNotice() {
  const box = document.getElementById("hfTokenNotice");
  if (!box) return;
  if (hfTokenSet) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const state = readSetupState();
  const chosen = readSelectedModels();
  const gated = [];
  const checkSlot = (role, slot) => {
    if (!(state[role] && state[role].checked)) return;
    const mid = chosen[slot];
    if (!mid) return;
    const item = findModelChoice(slot, mid);
    if (item && item.requires_hf_token && !gated.includes(mid)) gated.push(mid);
  };
  checkSlot("llama", "llama");
  checkSlot("instruct_llama", "instruct_llama");
  checkSlot("tts", "tts");
  checkSlot("image_gen", "image_sfw");
  checkSlot("image_gen", "image_nsfw");
  if (!gated.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.innerHTML =
    escapeHtml(tr("cluster.gated_model_selected", { models: gated.join(", ") })) + " &mdash; " +
    '<a href="#" style="color:inherit;text-decoration:underline" onclick="jumpToHfToken(event)">' + escapeHtml(tr("cluster.set_hf_token")) + '</a>.';
  box.classList.remove("hidden");
}

// shared field helpers: renderSettings and the Proton Mail setup rendering both use them
function setVal(id, val) {
  const el = document.getElementById(id);
  if (el) el.value = (val !== undefined && val !== null) ? String(val) : "";
}

function val(id) {
  return (document.getElementById(id)?.value || "").trim();
}

function renderSettings(s) {
  const cname = s.cluster_name || "";
  document.getElementById("headerCluster").textContent = cname ? ("· " + cname) : "";
  document.title = cname ? ("Rückgrat · Cluster (" + cname + ")") : "Rückgrat · Cluster";
  hfTokenSet = Boolean((s.advanced || {}).hf_token_set);
  updateHfTokenNotice();
  if (settingsDirty || clusterNameDirty || cloudflareDirty || (document.activeElement && (document.activeElement.closest("#settingsForm") || document.activeElement.closest("#setupCloudflare")))) return;
  document.getElementById("setClusterName").value = s.cluster_name || "";
  document.getElementById("setSourceUrl").value = s.default_source_url || "";
  updateSourceBranchPickers();
  savedLocalSourceNodeId = s.local_source_node_id || "";
  document.getElementById("setLocalSourceDir").value = s.local_source_dir || "";
  const internetHubManager = document.getElementById("advAllowInternetHubManager");
  if (internetHubManager && document.activeElement !== internetHubManager) internetHubManager.checked = s.allow_internet_hub_manager === true;
  renderLocalSourceNodeOptions(currentNodes);
  updateLocalSourceBadge();
  const adv = s.advanced || {};
  setVal("advSignupMode", adv.signup_mode || "invite");
  setVal("advHubPort", adv.hub_port ?? 14223);
  setVal("advHubDocs", adv.hub_docs || "false");
  setVal("advHubFetchAllow", adv.hub_fetch_allow || "");
  const hfInput = document.getElementById("advHfToken");
  if (hfInput) {
    hfInput.value = "";
    hfInput.placeholder = adv.hf_token_set ? "****************" : tr("cluster.hf_token_placeholder");
  }
  setVal("advCaddyEnabled", adv.caddy_enabled || "true");
  setVal("advCaddyHttpsPort", adv.caddy_https_port ?? 443);
  setVal("advCaddyHttpPort", adv.caddy_http_port ?? 80);
  setVal("advCaddyHost", adv.caddy_host || "rueckgrat.hub");
  setVal("advCaddyExtraHosts", adv.caddy_extra_hosts || "");
  setVal("advCaddyFingerprint", adv.caddy_cert_fingerprint || "");
  document.getElementById("advCfEnabled").checked = (adv.cloudflare_enabled || "false") === "true";
  renderMatrixSetup(adv);
  renderProtonmailSetup(adv);
  updateCloudflareFields();
  setVal("advCfHostname", adv.cloudflare_hostname || "");
  savedCloudflareNodeId = adv.cloudflare_node_id || "";
  renderCloudflareNodeOptions(currentNodes);
  const cfInput = document.getElementById("advCfToken");
  if (cfInput) {
    cfInput.value = "";
    cfInput.placeholder = adv.cloudflare_tunnel_token_set ? "****************" : tr("cluster.tunnel_token_placeholder");
  }
  setVal("advMaintStart", adv.maintenance_start || "02:00");
  setVal("advMaintEnd", adv.maintenance_end || "05:00");
  setVal("advMaintBatch", adv.maintenance_batch ?? 50);
  setVal("advMaintInterval", adv.maintenance_interval ?? 15);
  setVal("advMaintSmallBatch", adv.maintenance_small_batch ?? 10);
  setVal("advTasksMax", adv.tasks_max ?? 20);
  setVal("advTasksMinInterval", adv.tasks_min_interval ?? 15);
  setVal("advFileShare", adv.file_share || "none");
  setVal("advFileShareExclude", adv.file_share_exclude || "");
  setVal("advSmbPort", adv.smb_port ?? 445);
  setVal("advJobCalls", adv.job_worker_calls ?? 1000);
  setVal("advJobMinutes", adv.job_worker_minutes ?? 480);
  setVal("advJobJson", adv.job_worker_json || "true");
  setVal("advSandboxRuntime", adv.sandbox_runtime || "runsc");
  setVal("advSandboxIdle", adv.sandbox_idle_minutes ?? 1440);
  setVal("advSandboxBackupMb", adv.sandbox_backup_max_mb ?? 0);
  setVal("advIndexMaxKb", adv.index_max_kb ?? 256);
  setVal("advCamDetection", adv.camera_detection || "true");
  setVal("advGo2rtcPort", adv.go2rtc_api_port ?? 1984);
  setVal("advStorCamDays", adv.storage_camera_days ?? 14);
  setVal("advStorCamMb", adv.storage_camera_max_mb ?? 20480);
  setVal("advStorChatsDays", adv.storage_chats_days ?? 365);
  setVal("advStorChatsMb", adv.storage_chats_max_mb ?? 10240);
  setVal("advStorTranscriptsDays", adv.storage_transcripts_days ?? 365);
  setVal("advStorTranscriptsMb", adv.storage_transcripts_max_mb ?? 2048);
  setVal("advStorAnalyticsDays", adv.storage_analytics_days ?? 90);
  setVal("advStorAnalyticsMb", adv.storage_analytics_max_mb ?? 200);
  setVal("advStorCalendarDays", adv.storage_calendar_days ?? 90);
  setVal("advStorCalendarMb", adv.storage_calendar_max_mb ?? 50);
  setVal("advStorMemoriesDays", adv.storage_memories_days ?? 3650);
  setVal("advStorMemoriesMb", adv.storage_memories_max_mb ?? 500);
  setVal("advStorSandboxDays", adv.storage_sandbox_days ?? 30);
  setVal("advStorSandboxMb", adv.storage_sandbox_max_mb ?? 5120);
  setVal("advStorMapTilesDays", adv.storage_map_tiles_days ?? 30);
  setVal("advStorMapTilesMb", adv.storage_map_tiles_max_mb ?? 500);
  setVal("advStorWarnPct", adv.storage_warn_free_pct ?? 10);
  setVal("advStorWarnGb", adv.storage_warn_free_gb ?? 20);
}

function renderPeerCard(peer, prefix) {
  const url = peer.agent_url || ("https://" + peer.ip + ":" + (peer.port || 8443));
  const idAttr = prefix + "_" + escapeHtml(peer.node_id || url).replace(/[^a-zA-Z0-9_-]/g, "_");
  const isWorker = peer.mode === "worker";
  const clusterNote = isWorker
    ? ' <span class="muted">(' + escapeHtml(peer.cluster_name ? tr("cluster.already_configured_cluster", { cluster: peer.cluster_name }) : tr("cluster.already_configured")) + ')</span>'
    : '';
  const actions = isWorker
    ? '<button type="button" data-pair-url="' + escapeHtml(url) + '">' + escapeHtml(tr("cluster.reconnect")) + '</button>'
    : '<input id="code_' + idAttr + '" style="width:120px" placeholder="' + escapeHtml(tr("cluster.pairing_code_placeholder")) + '" maxlength="12">' +
      '<button type="button" data-pair-url="' + escapeHtml(url) + '" data-code-input="code_' + idAttr + '">' + escapeHtml(tr("cluster.approve_pair")) + '</button>';
  return (
    '<div class="peer-row">' +
      '<div>' +
        '<strong>' + escapeHtml(peer.hostname || peer.node_id || url) + '</strong>' + clusterNote +
        '<div class="muted"><a class="peer-url" href="' + escapeHtml(url) + '" target="_blank" rel="noopener">' + escapeHtml(url) + '</a> &middot; ' + escapeHtml(fmtHardware(peer.hardware)) + '</div>' +
      '</div>' +
      '<div class="row">' + actions + '</div>' +
    '</div>'
  );
}

let existingSearchActive = false;

function renderExistingPeers(peers) {
  const el = document.getElementById("existingPeersList");
  if (!existingSearchActive) {
    el.innerHTML = "";
    return;
  }
  if (!peers.length) {
    el.innerHTML = '<p class="muted" style="margin-top:.6rem">' + escapeHtml(tr("cluster.no_existing_workers")) + '</p>';
    return;
  }
  el.innerHTML =
    '<div class="muted" style="margin:.75rem 0 .35rem;font-weight:600">' + escapeHtml(tr("cluster.existing_nodes_lan")) + '</div>' +
    peers.map(p => renderPeerCard(p, "existing")).join("");
}

function renderPeers(peers) {
  const el = document.getElementById("peersList");
  if (!peers.length) {
    el.innerHTML = '<p class="muted">' + escapeHtml(tr("cluster.no_unpaired_discovered")) + '</p>';
    return;
  }
  const active = document.activeElement;
  if (active && active.closest("#peersList") && active.tagName === "INPUT") {
    return;
  }
  const savedCodes = {};
  el.querySelectorAll('input[id^="code_"]').forEach(inp => {
    if (inp.value) savedCodes[inp.id] = inp.value;
  });
  el.innerHTML = peers.map(p => renderPeerCard(p, "lan")).join("");
  Object.keys(savedCodes).forEach(id => {
    const inp = document.getElementById(id);
    if (inp) inp.value = savedCodes[id];
  });
}

const ROLE_DESCRIPTIONS = {
  hub: "Central control plane, database, chat & media API",
  image_gen: "Local image generation (diffusion models)",
  tts: "Text-to-speech voice synthesis",
  stt: "Speech-to-text transcription",
  embedding: "Text embeddings for memory & semantic search",
  decision: "Fast decision and routing model",
  cameras: "IP camera ingestion, detection & alerts (host network)",
  llama: "Primary LLM inference server (llama.cpp)",
  instruct_llama: "Secondary instruct LLM server (llama.cpp)",
  sandbox: "Isolated per-contact Docker containers for code & files (assign one or more nodes)",
};

const dirtyNodes = new Set();
const VALID_ROLE_ORDER = ["hub", "image_gen", "tts", "stt", "embedding", "decision", "cameras", "llama", "instruct_llama", "sandbox"];

let setupDirty = false;
let nomadDirty = false;
let nomadSettings = null;
let serviceSettings = {};
let serviceAdvDirty = false;
const serviceAdvOpen = {};
let setupFeatures = [];
let roleEstimates = {};
let modelChoices = {};
let selectedModels = {};
let sdxlConfigDiskGb = 0;
let estimatesArePlaceholder = true;
let estimatesSource = "placeholder";
let activeRoleAssignments = {};
const setupExpanded = {};
let currentNodes = [];

function nodeVramGb(n) {
  const gpus = (n.hardware && Array.isArray(n.hardware.gpus)) ? n.hardware.gpus : [];
  return gpus.reduce((sum, g) => sum + ((g.vram_total_mb || g.vram_mb || 0) / 1024), 0);
}

function nodeRamGb(n) {
  const hw = n.hardware || {};
  return (hw.ram_total_mb || hw.memory_total_mb || 0) / 1024;
}

function nodeDiskFreeGb(n) {
  const hw = n.hardware || {};
  return hw.disk_free_gb || (hw.disk_free_mb ? hw.disk_free_mb / 1024 : 0);
}

function nodeOptionLabel(n) {
  const vram = nodeVramGb(n);
  return (n.hostname || n.node_id) + (vram > 0 ? " (" + tr("cluster.gb_gpu", { gb: Math.round(vram) }) + ")" : " (" + tr("cluster.no_gpu") + ")");
}

function featureServices(f) {
  if (Array.isArray(f.services) && f.services.length) return f.services;
  return (f.roles || []).map(r => ({ id: r, label: r, description: ROLE_DESCRIPTIONS[r] || "" }));
}

function allServiceIds() {
  const ids = [];
  setupFeatures.forEach(f => featureServices(f).forEach(sv => { if (!ids.includes(sv.id)) ids.push(sv.id); }));
  return ids;
}

// Catalog labels and descriptions come from the Hub in English; translate them by id.
function catalogText(kind, id, fallback) {
  const key = "catalog." + kind + "." + id;
  const text = tr(key);
  return text === key ? (fallback || "") : text;
}

function serviceLabel(role) {
  for (const f of setupFeatures) {
    const sv = featureServices(f).find(x => x.id === role);
    if (sv) return catalogText("role", role, sv.label);
  }
  return catalogText("role", role, role);
}

function featureLabel(f) {
  return catalogText("feature", f.id, f.label);
}

function featureDescription(f) {
  return catalogText("feature_desc", f.id, f.description);
}

function nodeName(nodeId) {
  const n = currentNodes.find(x => x.node_id === nodeId);
  return n ? (n.hostname || n.node_id) : nodeId;
}

function serviceDescription(sv) {
  return catalogText("role_desc", sv.id, ROLE_DESCRIPTIONS[sv.id] || sv.description || "");
}

function findModelChoice(slot, modelId) {
  const list = modelChoices[slot] || [];
  return list.find(m => m.id === modelId) || null;
}

function readSelectedModels() {
  const out = Object.assign({}, selectedModels);
  ["llama", "instruct_llama", "tts", "image_sfw", "image_nsfw", "camera_detection"].forEach(slot => {
    const sel = document.getElementById("model_" + slot);
    if (sel && sel.value) out[slot] = sel.value;
  });
  return out;
}

function effectiveRoleEstimates() {
  const out = {};
  Object.keys(roleEstimates).forEach(k => { out[k] = Object.assign({}, roleEstimates[k]); });
  const chosen = readSelectedModels();
  ["llama", "instruct_llama", "tts"].forEach(role => {
    const m = findModelChoice(role, chosen[role]);
    if (m) {
      out[role] = { ram_gb: m.ram_gb || 0, vram_gb: m.vram_gb || 0, disk_gb: m.disk_gb || 0, models: [m.id] };
    }
  });
  const sfw = findModelChoice("image_sfw", chosen.image_sfw);
  const nsfw = findModelChoice("image_nsfw", chosen.image_nsfw);
  const imgList = [];
  if (sfw) imgList.push(sfw);
  if (nsfw && (!sfw || nsfw.id !== sfw.id)) imgList.push(nsfw);
  if (imgList.length) {
    let disk = imgList.reduce((acc, m) => acc + (m.disk_gb || 0), 0);
    if (imgList.some(m => m.needs_sdxl_config) && sdxlConfigDiskGb > 0) disk += sdxlConfigDiskGb;
    const vram = Math.max(...imgList.map(m => m.vram_gb || 0));
    const ram = Math.max(...imgList.map(m => m.ram_gb || 0));
    out.image_gen = {
      ram_gb: Math.round(ram * 100) / 100,
      vram_gb: Math.round(vram * 100) / 100,
      disk_gb: Math.round(disk * 100) / 100,
      models: imgList.map(m => m.id),
    };
  }
  return out;
}

function modelOptionLabel(choice, isImage) {
  const parts = [];
  if (isImage && choice.comment) {
    const short = choice.comment.length > 42 ? choice.comment.slice(0, 42) + "..." : choice.comment;
    parts.push(short);
  }
  if ((choice.vram_gb || 0) > 0) parts.push(tr("cluster.gb_vram", { gb: (choice.vram_gb || 0).toFixed(1) }));
  if ((choice.disk_gb || 0) > 0) parts.push(tr("cluster.gb_hdd", { gb: (choice.disk_gb || 0).toFixed(1) }));
  return parts.length ? (choice.id + " (" + parts.join(" · ") + ")") : choice.id;
}

function renderModelSelect(slot, label, currentVal, disabled, isImage) {
  const list = modelChoices[slot] || [];
  if (!list.length) return "";
  const opts = list.map(m =>
    '<option value="' + escapeHtml(m.id) + '"' + (m.id === currentVal ? " selected" : "") + '>' + escapeHtml(modelOptionLabel(m, isImage)) + '</option>'
  ).join("");
  return (
    '<label class="model-field">' + escapeHtml(label) +
      '<select class="model-select" id="model_' + escapeHtml(slot) + '" data-model-slot="' + escapeHtml(slot) + '"' + (disabled ? " disabled" : "") + '>' + opts + '</select>' +
    '</label>'
  );
}

function renderServiceModels(roleId, checked, models) {
  if (roleId === "llama") {
    return '<div class="service-models">' + renderModelSelect("llama", tr("cluster.model"), models.llama || "", !checked, false) + renderServiceAdvancedToggle(roleId) + '</div>';
  }
  if (roleId === "instruct_llama") {
    return '<div class="service-models">' + renderModelSelect("instruct_llama", tr("cluster.model"), models.instruct_llama || "", !checked, false) + renderServiceAdvancedToggle(roleId) + '</div>';
  }
  if (roleId === "tts") {
    return '<div class="service-models">' + renderModelSelect("tts", tr("cluster.model"), models.tts || "", !checked, false) + '</div>';
  }
  if (roleId === "image_gen") {
    return (
      '<div class="service-models">' +
        renderModelSelect("image_sfw", "SFW", models.image_sfw || "", !checked, true) +
        renderModelSelect("image_nsfw", "NSFW", models.image_nsfw || "", !checked, true) +
      '</div>'
    );
  }
  if (roleId === "cameras") {
    return (
      '<div class="service-models">' +
        renderModelSelect("camera_detection", tr("cluster.model"), models.camera_detection || "", !checked, false) +
        ((modelChoices.camera_detection || []).length ? infoHintHtml(tr("cluster.camera_detection_model_help")) : "") +
      '</div>'
    );
  }
  if (roleId === "stt") {
    return '<div class="service-models">' + renderServiceAdvancedToggle(roleId) + '</div>';
  }
  return "";
}

function roleResourceHint(role, estimates) {
  const map = estimates || effectiveRoleEstimates();
  const e = map[role];
  if (!e) return "";
  const parts = [];
  if ((e.vram_gb || 0) > 0) parts.push(tr("cluster.gb_vram", { gb: (e.vram_gb || 0).toFixed(1) }));
  if ((e.disk_gb || 0) > 0) parts.push(tr("cluster.gb_hdd", { gb: (e.disk_gb || 0).toFixed(1) }));
  return parts.join(" \u00b7 ");
}

function updateSetupResourceHints() {
  const estimates = effectiveRoleEstimates();
  document.querySelectorAll("#setupFeatures .tree-child").forEach(row => {
    const rid = row.getAttribute("data-role");
    const hint = row.querySelector(".resource-hint");
    if (hint) hint.textContent = roleResourceHint(rid, estimates);
  });
}

function readSetupState() {
  const state = {};
  document.querySelectorAll("#setupFeatures .tree-child").forEach(row => {
    const rid = row.getAttribute("data-role");
    const checked = row.querySelector(':scope > input[type="checkbox"]').checked;
    const multi = row.querySelector(".node-multi-select");
    if (multi) {
      const selected = Array.from(multi.querySelectorAll("input.node-multi-cb:checked")).map(cb => cb.value);
      state[rid] = { checked: checked, node: selected, multi: true };
    } else {
      const nodeSel = row.querySelector("select.node-select");
      state[rid] = { checked: checked, node: nodeSel ? nodeSel.value : "", multi: false };
    }
  });
  return state;
}

function isBranchExpanded(f, anyChecked) {
  if (Object.prototype.hasOwnProperty.call(setupExpanded, f.id)) return setupExpanded[f.id];
  return f.id === "chat" || anyChecked;
}

function renderNomadSetup(nomad) {
  nomadSettings = nomad || {};
  const box = document.getElementById("setupNomad");
  if (!box) return;
  const activeEl = document.activeElement;
  if (nomadDirty && activeEl && activeEl.closest("#setupNomad")) return;
  if (nomadDirty) { updateNomadFields(); return; }
  const n = nomadSettings;
  document.getElementById("nomadEnabled").checked = !!n.enabled;
  document.getElementById("nomadUrl").value = n.url || "";
  const port = document.getElementById("nomadMeiliPort");
  port.value = (n.meilisearch_port && n.meilisearch_port !== 8600) ? n.meilisearch_port : "";
  updateNomadFields();
}

function updateNomadFields() {
  const enabled = document.getElementById("nomadEnabled").checked;
  document.getElementById("nomadFields").classList.toggle("hidden", !enabled);
  const out = document.getElementById("nomadResolved");
  if (!enabled) { out.textContent = ""; return; }
  const typed = (document.getElementById("nomadUrl").value || "").trim();
  out.textContent = typed ? "" : tr("cluster.nomad_enter_address");
}

function readNomadSetup() {
  return {
    enabled: document.getElementById("nomadEnabled").checked,
    url: (document.getElementById("nomadUrl").value || "").trim(),
    meilisearch_port: (document.getElementById("nomadMeiliPort").value || "").trim(),
  };
}


const SERVICE_ADVANCED = {
  llama: { titleKey: "cluster.adv_primary_llm", port: "llama_server_port", portLabelKey: "cluster.llm_server_port", portDefault: 8080, tuning: true, slot: "llama" },
  instruct_llama: { titleKey: "cluster.adv_instruct", port: "instruct_server_port", portLabelKey: "cluster.instruct_server_port", portDefault: 8081, tuning: true, slot: "instruct_llama" },
  stt: { titleKey: "cluster.adv_stt", port: "stt_workers", portLabelKey: "cluster.stt_workers", portDefault: 4, tuning: false },
};
const TUNING_KEYS = ["max_context", "gpu_layers", "flash_attn", "temp", "n_parallel", "extra_args"];

function serviceTuningDefaults(service) {
  const spec = SERVICE_ADVANCED[service];
  const fallback = service === "instruct_llama"
    ? { max_context: 16384, gpu_layers: -1, flash_attn: "on", temp: 0.0, n_parallel: 2, extra_args: "--cache-type-k q8_0 --cache-type-v q8_0" }
    : { max_context: 4096, gpu_layers: -1, flash_attn: "on", temp: 0.7, n_parallel: 2, extra_args: "" };
  const chosen = readSelectedModels()[spec.slot];
  const reg = (findModelChoice(spec.slot, chosen) || {}).llama || {};
  const out = {};
  TUNING_KEYS.forEach(k => { out[k] = (reg[k] !== undefined && reg[k] !== null && reg[k] !== "") ? reg[k] : fallback[k]; });
  return out;
}

function renderServiceAdvancedToggle(service) {
  if (!SERVICE_ADVANCED[service]) return "";
  const open = !!serviceAdvOpen[service];
  return '<button type="button" class="secondary service-adv-toggle" data-service-adv="' + escapeHtml(service) + '" aria-expanded="' + (open ? "true" : "false") + '">' + escapeHtml(tr("cluster.advanced")) + ' ' + (open ? "\u25be" : "\u25b8") + '</button>';
}

function serviceAdvancedDefaults(service) {
  const spec = SERVICE_ADVANCED[service];
  const out = {};
  out[spec.port] = spec.portDefault;
  if (spec.tuning) Object.assign(out, serviceTuningDefaults(service));
  return out;
}

function sameSettingValue(a, b) {
  const sa = String(a ?? "").trim();
  const sb = String(b ?? "").trim();
  if (sa === sb) return true;
  if (sa !== "" && sb !== "" && !isNaN(sa) && !isNaN(sb)) return Number(sa) === Number(sb);
  return false;
}

// Defaults currently shown in each panel (for the model selected when it was rendered or last changed).
const serviceAdvShownDefaults = {};

function renderServiceAdvancedPanel(service) {
  const spec = SERVICE_ADVANCED[service];
  if (!spec) return "";
  const saved = serviceSettings[service] || {};
  const open = !!serviceAdvOpen[service];
  const d = serviceAdvancedDefaults(service);
  serviceAdvShownDefaults[service] = d;
  const shown = key => {
    const v = saved[key];
    return (v === undefined || v === null || String(v).trim() === "") ? d[key] : v;
  };
  let fields = '<label class="field">' + escapeHtml(tr(spec.portLabelKey)) + '<input data-ss="' + service + '.' + spec.port + '" type="number" min="1"' + (spec.tuning ? ' max="65535"' : '') + ' value="' + escapeHtml(shown(spec.port)) + '"></label>';
  if (spec.tuning) {
    const flash = String(shown("flash_attn"));
    const flashOpts = ["on", "off", "auto"];
    if (!flashOpts.includes(flash)) flashOpts.unshift(flash);
    fields +=
      '<label class="field">max_context<input data-ss="' + service + '.max_context" data-tuning="max_context" type="number" min="512" value="' + escapeHtml(shown("max_context")) + '"></label>' +
      '<label class="field">gpu_layers<input data-ss="' + service + '.gpu_layers" data-tuning="gpu_layers" type="number" value="' + escapeHtml(shown("gpu_layers")) + '"></label>' +
      '<label class="field">flash_attn<select data-ss="' + service + '.flash_attn" data-tuning="flash_attn">' +
        flashOpts.map(o => '<option value="' + escapeHtml(o) + '"' + (flash === o ? " selected" : "") + '>' + escapeHtml(o) + '</option>').join("") +
      '</select></label>' +
      '<label class="field">temp<input data-ss="' + service + '.temp" data-tuning="temp" type="number" step="0.05" value="' + escapeHtml(shown("temp")) + '"></label>' +
      '<label class="field">n_parallel<input data-ss="' + service + '.n_parallel" data-tuning="n_parallel" type="number" min="1" value="' + escapeHtml(shown("n_parallel")) + '"></label>' +
      '<label class="field field-wide">extra_args<input data-ss="' + service + '.extra_args" data-tuning="extra_args" value="' + escapeHtml(shown("extra_args")) + '"></label>';
  }
  return (
    '<div class="service-adv' + (open ? "" : " hidden") + '" data-service-adv-panel="' + escapeHtml(service) + '">' +
      '<div class="node-adv-title">' + escapeHtml(tr(spec.titleKey)) + '</div>' +
      '<div class="adv-grid">' + fields + '</div>' +
      '<div class="row" style="margin-top:.6rem">' +
        '<button type="button" class="secondary service-adv-reset" data-service-adv-reset="' + escapeHtml(service) + '">' + escapeHtml(tr("cluster.reset_defaults")) + '</button>' +
      '</div>' +
    '</div>'
  );
}

function readServiceAdvanced() {
  // Only values that differ from the current defaults are sent, so untouched defaults stay "default"
  // (and follow the model's registry.json defaults) and reset fields clear a saved override.
  const out = {};
  document.querySelectorAll("#setupFeatures [data-ss]").forEach(el => {
    const [service, key] = el.getAttribute("data-ss").split(".");
    if (!out[service]) out[service] = {};
    const val = (el.value || "").trim();
    if (!val) return;
    const d = serviceAdvancedDefaults(service);
    if (key in d && sameSettingValue(val, d[key])) return;
    out[service][key] = val;
  });
  return out;
}

function renderServiceAdvanced(saved) {
  if (!serviceAdvDirty) serviceSettings = saved || {};
}

function resetServiceAdvanced(service) {
  const panel = document.querySelector('#setupFeatures [data-service-adv-panel="' + CSS.escape(service) + '"]');
  if (!panel) return;
  const d = serviceAdvancedDefaults(service);
  panel.querySelectorAll("[data-ss]").forEach(el => {
    const key = el.getAttribute("data-ss").split(".")[1];
    if (key in d) el.value = d[key];
  });
  serviceAdvShownDefaults[service] = d;
  serviceAdvDirty = true;
  saveSetupModelsAndServices("services");
}

function updateServiceTuningDefaults(service) {
  const panel = document.querySelector('#setupFeatures [data-service-adv-panel="' + service + '"]');
  if (!panel) return;
  const prev = serviceAdvShownDefaults[service] || {};
  const d = serviceAdvancedDefaults(service);
  // Fields still at the previous model's default (or empty) follow the new model; edits are kept.
  panel.querySelectorAll("[data-tuning]").forEach(el => {
    const key = el.getAttribute("data-tuning");
    const cur = (el.value || "").trim();
    if (cur === "" || sameSettingValue(cur, prev[key])) el.value = d[key];
  });
  serviceAdvShownDefaults[service] = d;
}

function renderSetup(features, nodes, activeRoles) {
  setupFeatures = features || [];
  activeRoleAssignments = activeRoles || {};
  const el = document.getElementById("setupFeatures");
  if (!setupFeatures.length) {
    el.innerHTML = '<p class="muted">' + escapeHtml(tr("cluster.no_features")) + '</p>';
    return;
  }
  const activeEl = document.activeElement;
  if (activeEl && activeEl.closest("#setupSection") && (activeEl.tagName === "SELECT" || activeEl.tagName === "INPUT")) {
    return;
  }
  const draftServices = serviceAdvDirty ? readServiceAdvanced() : null;
  if (draftServices) serviceSettings = draftServices;
  const draft = setupDirty ? readSetupState() : null;
  const draftModels = setupDirty ? readSelectedModels() : selectedModels;
  const estimates = effectiveRoleEstimates();
  el.innerHTML = '<div class="setup-tree">' + setupFeatures.map(f => {
    const fid = escapeHtml(f.id);
    const services = featureServices(f);
    const children = services.map(sv => {
      const rid = escapeHtml(sv.id);
      const isMulti = Boolean(sv.multi_node || sv.id === "sandbox");
      let checked, target;
      if (draft && draft[sv.id]) {
        checked = draft[sv.id].checked;
        target = draft[sv.id].node;
      } else {
        checked = Object.prototype.hasOwnProperty.call(activeRoleAssignments, sv.id);
        target = activeRoleAssignments[sv.id] || (isMulti ? [] : "");
      }
      let nodeControl;
      let nodeSubrow = "";
      if (isMulti) {
        const chosen = new Set((Array.isArray(target) ? target : (target ? [target] : [])).filter(id => nodes.some(n => n.node_id === id)));
        const chips = nodes.map(n =>
          '<label class="node-chip">' +
            '<input type="checkbox" class="node-multi-cb" data-role="' + rid + '" value="' + escapeHtml(n.node_id) + '"' +
              (chosen.has(n.node_id) ? " checked" : "") + (checked ? "" : " disabled") + '>' +
            '<span>' + escapeHtml(nodeOptionLabel(n)) + '</span>' +
          '</label>'
        ).join("");
        // #245 the node chips sit in a full-width sub-row under the service row (like the model rows),
        // so the service row stays one line high and aligned with the tree elbow
        nodeControl = "";
        nodeSubrow = '<div class="node-multi-select service-models" id="svcnode_' + rid + '" data-role="' + rid + '">' + chips + '</div>';
      } else {
        if (Array.isArray(target)) target = target[0] || "";
        if (target && !nodes.some(n => n.node_id === target)) target = "";
        const opts = '<option value="">' + escapeHtml(tr("cluster.select_node")) + '</option>' + nodes.map(n =>
          '<option value="' + escapeHtml(n.node_id) + '"' + (n.node_id === target ? " selected" : "") + '>' + escapeHtml(nodeOptionLabel(n)) + '</option>'
        ).join("");
        nodeControl = '<select class="node-select" id="svcnode_' + rid + '" data-role="' + rid + '" ' + (checked ? "" : "disabled") + '>' + opts + '</select>';
      }
      return (
        '<div class="tree-item">' +
        '<div class="tree-child" data-role="' + rid + '" data-feature="' + fid + '">' +
          '<input type="checkbox" id="svc_' + rid + '" data-role="' + rid + '" ' + (checked ? "checked" : "") + '>' +
          '<label class="service-name" for="svc_' + rid + '"><span class="role-dot" style="background:' + roleColor(sv.id) + '"></span>' + escapeHtml(serviceLabel(sv.id)) +
          (serviceDescription(sv) ? ' ' + infoHintHtml(serviceDescription(sv)) : "") + '</label>' +
          '<span class="resource-hint">' + escapeHtml(roleResourceHint(sv.id, estimates)) + '</span>' +
          nodeControl +
          renderServiceModels(sv.id, checked, draftModels) +
          nodeSubrow +
        '</div>' +
        renderServiceAdvancedPanel(sv.id) +
        '</div>'
      );
    }).join("");
    const anyActive = services.some(sv => (draft && draft[sv.id]) ? draft[sv.id].checked : Object.prototype.hasOwnProperty.call(activeRoleAssignments, sv.id));
    const expanded = isBranchExpanded(f, anyActive);
    return (
      '<div class="tree-branch" data-feature="' + fid + '">' +
        '<div class="tree-parent">' +
          '<button type="button" class="tree-toggle" data-feature="' + fid + '" aria-expanded="' + (expanded ? "true" : "false") + '" title="' + escapeHtml(tr("cluster.expand_collapse")) + '">' + (expanded ? "\u25be" : "\u25b8") + '</button>' +
          '<input type="checkbox" class="feature-check" id="feat_' + fid + '" data-feature="' + fid + '">' +
          '<span class="tree-title">' +
            '<label class="feature-name" for="feat_' + fid + '">' + escapeHtml(featureLabel(f)) + '</label>' +
            (featureDescription(f) ? infoHintHtml(featureDescription(f)) : "") +
          '</span>' +
          '<span class="tree-summary" id="featsum_' + fid + '"></span>' +
        '</div>' +
        '<div class="tree-children' + (expanded ? "" : " collapsed") + '" data-feature="' + fid + '">' + children + '</div>' +
      '</div>'
    );
  }).join("") + '</div>';
  refreshSetupTree();
}

function refreshSetupTree() {
  const state = readSetupState();
  setupFeatures.forEach(f => {
    const services = featureServices(f);
    const parent = document.getElementById("feat_" + f.id);
    if (!parent) return;
    const checkedServices = services.filter(sv => state[sv.id] && state[sv.id].checked);
    parent.checked = services.length > 0 && checkedServices.length === services.length;
    parent.indeterminate = checkedServices.length > 0 && checkedServices.length < services.length;
    const summary = document.getElementById("featsum_" + f.id);
    if (!summary) return;
    if (!checkedServices.length) {
      summary.textContent = "";
      return;
    }
    const allTargets = [];
    checkedServices.forEach(sv => {
      const val = state[sv.id].node;
      if (Array.isArray(val)) val.forEach(id => { if (id) allTargets.push(id); });
      else if (val) allTargets.push(val);
    });
    const targets = Array.from(new Set(allTargets));
    const missing = checkedServices.some(sv => {
      const val = state[sv.id].node;
      return Array.isArray(val) ? val.length === 0 : !val;
    });
    let text;
    if (!targets.length) text = tr("cluster.no_node_chosen");
    else if (targets.length === 1) text = nodeName(targets[0]) + (missing ? " " + tr("cluster.unassigned_suffix") : "");
    else text = tr("cluster.split_across", { count: targets.length });
    if (checkedServices.length < services.length) text = tr("cluster.services_fraction", { checked: checkedServices.length, total: services.length }) + " \u00b7 " + text;
    summary.textContent = text;
  });
  updateHfTokenNotice();
}

function plannedRoleAssignments() {
  const assignments = {};
  Object.entries(readSetupState()).forEach(([rid, st]) => {
    if (st.checked) assignments[rid] = st.node;
  });
  return assignments;
}

function plannedRolesByNode() {
  const roles = {};
  currentNodes.forEach(n => {
    roles[n.node_id] = new Set((n.mode === "hub" || (n.roles || []).includes("hub")) ? ["hub"] : []);
  });
  Object.entries(plannedRoleAssignments()).forEach(([role, target]) => {
    const list = Array.isArray(target) ? target : (target ? [target] : []);
    list.forEach(nid => { if (nid && roles[nid]) roles[nid].add(role); });
  });
  const out = {};
  Object.keys(roles).forEach(nid => { out[nid] = VALID_ROLE_ORDER.filter(r => roles[nid].has(r)); });
  return out;
}

function effectiveRoles(n, planned) {
  if (setupDirty && planned && planned[n.node_id]) return planned[n.node_id];
  return n.roles || [];
}

function estimateUsage(n, roles) {
  const estimates = effectiveRoleEstimates();
  let ram = 0, vram = 0, disk = 0;
  Array.from(new Set(roles)).forEach(r => {
    const e = estimates[r];
    if (!e) return;
    ram += e.ram_gb || 0;
    vram += e.vram_gb || 0;
    disk += e.disk_gb || 0;
  });
  const ramTotal = nodeRamGb(n), vramTotal = nodeVramGb(n), diskFree = nodeDiskFreeGb(n);
  const issues = [];
  if (ramTotal > 0 && ram > ramTotal) issues.push("RAM");
  if (vram > 0 && vram > vramTotal) issues.push("VRAM");
  if (diskFree > 0 && disk > diskFree) issues.push("HDD");
  return { ram: ram, ramTotal: ramTotal, vram: vram, vramTotal: vramTotal, disk: disk, diskFree: diskFree, issues: issues };
}

function usageRow(label, used, total, isVram, roles, key) {
  const over = (total > 0 && used > total) || (total === 0 && used > 0);
  const denom = over ? used : (total > 0 ? total : 1);
  const estimates = effectiveRoleEstimates();
  const segs = Array.from(new Set(roles)).map(r => {
    const val = (estimates[r] && estimates[r][key]) || 0;
    if (val <= 0) return "";
    const pct = Math.min(100, (val / denom) * 100);
    const tip = escapeHtml(r + ": " + val.toFixed(1) + " GB " + label);
    return '<div class="usage-seg" style="width:' + pct.toFixed(2) + '%;background:' + roleColor(r) + '" title="' + tip + '"></div>';
  }).join("");
  const totalText = total > 0 ? total.toFixed(1) + " GB" : (isVram ? tr("cluster.no_gpu") : "?");
  return (
    '<div class="usage-row">' +
      '<span class="usage-label">' + label + '</span>' +
      '<div class="usage-track' + (over ? ' over' : '') + '">' + segs + '</div>' +
      '<span class="usage-value' + (over ? ' over' : '') + '">' + used.toFixed(1) + ' / ' + totalText + '</span>' +
    '</div>'
  );
}

function renderUsage(n, roles, pending) {
  const u = estimateUsage(n, roles);
  const fits = u.issues.length === 0;
  return (
    '<div class="usage">' +
      usageRow("RAM", u.ram, u.ramTotal, false, roles, "ram_gb") +
      usageRow("VRAM", u.vram, u.vramTotal, true, roles, "vram_gb") +
      usageRow("HDD", u.disk, u.diskFree, false, roles, "disk_gb") +
      '<div class="usage-foot">' +
        (fits ? '<span class="pill ok">' + escapeHtml(tr("cluster.fits")) + '</span>' : '<span class="pill err">' + escapeHtml(tr("cluster.over_capacity", { issues: u.issues.join(", ") })) + '</span>') +
        (pending ? '<span class="pill pending">' + escapeHtml(tr("cluster.pending_changes")) + '</span>' : '') +
        '<span class="muted usage-estimate">' + (estimatesSource === "registry.json" ? tr("cluster.estimated_registry") : tr("cluster.estimated_placeholder")) + '</span>' +
      '</div>' +
    '</div>'
  );
}

function renderRolePills(roles) {
  if (!roles.length) return '<span class="muted" style="font-size:.85rem">' + escapeHtml(tr("nodes.no_services_assigned")) + '</span>';
  return roles.map(r => '<span class="pill"><span class="role-dot" style="background:' + roleColor(r) + '"></span>' + escapeHtml(r) + '</span>').join("");
}

function refreshNodeSummaries() {
  const planned = setupDirty ? plannedRolesByNode() : null;
  currentNodes.forEach(n => {
    const sel = CSS.escape(n.node_id);
    const card = document.querySelector('#nodesList .node-card[data-node="' + sel + '"]');
    if (!card) return;
    const roles = effectiveRoles(n, planned);
    const pending = setupDirty;
    card.querySelector(".role-pills").innerHTML = renderRolePills(roles);
    card.querySelector('[id^="usage_"]').innerHTML = renderUsage(n, roles, pending);
  });
}

function renderNodes(nodes, validBackends) {
  const el = document.getElementById("nodesList");
  if (!nodes.length) {
    el.innerHTML = '<p class="muted">' + escapeHtml(tr("cluster.no_paired_nodes")) + '</p>';
    return;
  }
  const active = document.activeElement;
  if (active && active.closest("#nodesList") && (active.tagName === "INPUT" || active.tagName === "SELECT")) {
    return;
  }
  if (hasSelectionInside(el)) return;
  const openAdvanced = new Set(
    Array.from(el.querySelectorAll("details[data-node]")).filter(d => d.open).map(d => d.getAttribute("data-node"))
  );
  const openCompose = {};
  el.querySelectorAll("pre.compose").forEach(pre => {
    if (!pre.classList.contains("hidden")) openCompose[pre.id] = pre.textContent;
  });
  const savedDrafts = {};
  const savedMsgs = {};
  el.querySelectorAll('.node-card[data-node] span.msg[id^="msg_"]').forEach(span => {
    if (span.textContent) savedMsgs[span.id.slice(4)] = { text: span.textContent, kind: span.classList.contains("err") ? "err" : (span.classList.contains("ok") ? "ok" : "") };
  });
  dirtyNodes.forEach(nid => {
    const card = el.querySelector('.node-card[data-node="' + CSS.escape(nid) + '"]');
    if (!card) return;
    savedDrafts[nid] = {
      gpu: card.querySelector('select[id^="gpu_"]')?.value,
      src: card.querySelector('input[id^="src_"]')?.value,
      settings: readNodeAdvancedFromCard(card),
    };
  });
  el.innerHTML = nodes.map(n => {
    const nid = escapeHtml(n.node_id);
    const draft = savedDrafts[n.node_id];
    const effectiveGpu = (draft && draft.gpu !== undefined) ? draft.gpu : n.gpu_backend;
    const effectiveSrc = (draft && draft.src !== undefined) ? draft.src : (n.source_url || "");
    const ns = (draft && draft.settings) ? draft.settings : (n.settings || {});
    const dotClass = n.online ? "dot-ok" : "dot-offline";
    const statusText = n.online ? tr("nodes.online") : tr("nodes.offline");
    const backendOpts = validBackends.map(b =>
      '<option value="' + escapeHtml(b) + '" ' + (effectiveGpu === b ? "selected" : "") + '>' + escapeHtml(b) + '</option>'
    ).join("");
    return (
      '<div class="node-card" data-node="' + nid + '">' +
        '<div class="node-head">' +
          '<div>' +
            '<span class="status-dot ' + dotClass + '"></span>' +
            '<strong>' + escapeHtml(n.hostname || n.node_id) + '</strong>' +
            (n.ip ? ' <span class="muted">&middot; ' + escapeHtml(n.ip) + '</span>' : '') +
            ' <span class="muted">(' + escapeHtml(nodeModeLabel(n.mode)) + ')</span>' +
          '</div>' +
          '<div class="node-head-actions" style="display:flex;align-items:center;gap:.75rem;flex-wrap:wrap">' +
            '<span class="' + (n.online ? 'txt-ok' : 'txt-err') + '">' + statusText + '</span>' +
            '<button type="button" class="secondary" style="padding:.2rem .55rem;font-size:.8rem" data-update-node="' + nid + '">' + escapeHtml(tr("cluster.update_agent")) + '</button>' +
            '<button type="button" class="danger" style="padding:.2rem .55rem;font-size:.8rem" data-remove-node="' + nid + '">' + escapeHtml(tr("cluster.remove_node")) + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="meta-line">' +
          escapeHtml(fmtHardware(n.hardware)) + '<br>' +
          fmtNodeContainers(n.containers) +
          ((ns.host_models_dir || (n.roles || []).some(r => r !== "hub"))
            ? '<br>' + escapeHtml(tr("cluster.models_dir")) + ' <code>' + escapeHtml(ns.host_models_dir || "/var/lib/Rueckgrat/models") + '</code>' +
              (ns.host_models_dir ? ' <span class="muted">(' + escapeHtml(tr("cluster.custom")) + ')</span>' : '')
            : '') +
        '</div>' +
        renderNodeAgentLine(n) +
        renderNodeStackLine(n, true) +
        renderNodeOtherError(n) +
        '<div class="role-pills" id="pills_' + nid + '"></div>' +
        '<div id="usage_' + nid + '"></div>' +
        '<details data-node="' + nid + '"' + (openAdvanced.has(nid) ? " open" : "") + '>' +
          '<summary>' + escapeHtml(tr("cluster.advanced")) + '</summary>' +
          '<div class="row" style="margin-top:.6rem">' +
            '<label class="muted">' + escapeHtml(tr("cluster.gpu_type")) + ' <select id="gpu_' + nid + '">' + backendOpts + '</select></label>' +
            '<input id="src_' + nid + '" style="flex:1;min-width:200px" value="' + escapeHtml(effectiveSrc) + '" placeholder="' + escapeHtml(tr("cluster.source_override_placeholder")) + '">' +
            sourceBranchPickerHtml("src_" + nid) +
            '<span class="muted source-branch-hint hidden">' + escapeHtml(tr("cluster.branch_picker_unavailable")) + '</span>' +
            '<span id="msg_' + nid + '" class="msg" style="margin:0"></span>' +
          '</div>' +
          '<div class="node-adv-section">' +
            '<div class="node-adv-title">' + escapeHtml(tr("cluster.node_runtime_paths")) + '</div>' +
            '<div class="adv-grid">' +
              '<label class="field field-wide">' + escapeHtml(tr("cluster.models_directory")) + '<input data-ns="host_models_dir" value="' + escapeHtml(ns.host_models_dir || "/var/lib/Rueckgrat/models") + '" title="' + escapeHtml(tr("cluster.models_directory_title")) + '"></label>' +
              '<label class="field">' + escapeHtml(tr("cluster.node_port")) + '<input data-ns="node_port" type="number" min="1" max="65535" value="' + escapeHtml(ns.node_port ?? 8001) + '"></label>' +
            '</div>' +
          '</div>' +
          '<div class="row node-compose-row" style="margin-top:.75rem">' +
            '<button type="button" class="secondary" data-compose-node="' + nid + '">' + escapeHtml(tr("cluster.preview_compose")) + '</button>' +
            '<button type="button" class="secondary copy-log-btn" data-copy-log="compose_' + nid + '">' + escapeHtml(tr("common.copy")) + '</button>' +
          '</div>' +
          '<pre id="compose_' + nid + '" class="compose hidden"></pre>' +
        '</details>' +
      '</div>'
    );
  }).join("");
  refreshNodeSummaries();
  updateSourceBranchPickers();
  updateDeployElapsed();
  Object.keys(openCompose).forEach(id => {
    const pre = document.getElementById(id);
    if (pre) {
      pre.textContent = openCompose[id];
      pre.classList.remove("hidden");
    }
  });
  Object.entries(savedMsgs).forEach(([nid, m]) => {
    const span = document.getElementById("msg_" + nid);
    if (span) {
      span.className = "msg" + (m.kind ? " " + m.kind : "");
      span.textContent = m.text;
    }
  });
}

const NODE_SETTING_DEFAULTS = { host_models_dir: "/var/lib/Rueckgrat/models", node_port: 8001 };

function readNodeAdvancedFromCard(card) {
  const settings = { llama: {}, instruct_llama: {} };
  if (!card) return settings;
  card.querySelectorAll("[data-ns]").forEach(el => {
    const path = el.getAttribute("data-ns");
    const val = (el.value || "").trim();
    if (!val) return;
    // a value equal to the default stays "default" (not stored as a custom override)
    if (path in NODE_SETTING_DEFAULTS && sameSettingValue(val, NODE_SETTING_DEFAULTS[path])) return;
    if (path.includes(".")) {
      const [grp, key] = path.split(".");
      settings[grp][key] = val;
    } else {
      settings[path] = val;
    }
  });
  return settings;
}

// background polls keep the last rendered Paired Nodes on a transient failure (e.g. "Failed to fetch"
// while the hub restarts) and only show the error after several consecutive failed polls
const STATE_POLL_FAILURE_LIMIT = 3;
let stateLoading = false;
let stateLoaded = false;
let statePollFailures = 0;
let stateReloadQueued = false;

async function loadState(background) {
  if (stateLoading) {
    // a refresh after a user action waits for the running load instead of being dropped
    if (!background) stateReloadQueued = true;
    return;
  }
  stateLoading = true;
  try {
    const url = existingSearchActive ? "/api/cluster/nodes?include_existing=true" : "/api/cluster/nodes";
    const data = await apiFetch(url);
    showApp();
    renderSettings(data.settings || {});
    renderPeers(data.discovered_peers || []);
    if (existingSearchActive) renderExistingPeers(data.existing_peers || []);
    currentNodes = data.nodes || [];
    renderCloudflareNodeOptions(currentNodes);
    renderLocalSourceNodeOptions(currentNodes);
    updateLocalSourceBadge();
    roleEstimates = data.role_estimates || {};
    modelChoices = data.model_choices || {};
    selectedModels = data.models || (data.settings && data.settings.models) || {};
    sdxlConfigDiskGb = data.sdxl_config_disk_gb || 0;
    estimatesArePlaceholder = data.estimates_are_placeholder !== false;
    estimatesSource = data.estimates_source || (estimatesArePlaceholder ? "placeholder" : "registry.json");
    renderSetup(data.features || [], currentNodes, data.active_role_assignments || data.active_feature_assignments || {});
    renderNomadSetup((data.settings || {}).nomad || {});
    renderServiceAdvanced((data.settings || {}).service_settings || {});
    renderNodes(currentNodes, data.valid_gpu_backends || []);
    stateLoaded = true;
    statePollFailures = 0;
  } catch (err) {
    if (err.message !== "Unauthorized") {
      if (background && stateLoaded) statePollFailures++;
      if (!background || !stateLoaded || statePollFailures >= STATE_POLL_FAILURE_LIMIT) {
        document.getElementById("nodesList").innerHTML = '<p class="msg err">' + escapeHtml(err.message) + '</p>';
      }
    }
  } finally {
    stateLoading = false;
    if (stateReloadQueued) {
      stateReloadQueued = false;
      loadState();
    }
  }
}

// pairing/reconnect buttons (and their code inputs) of one agent, across the discovered, existing and probed lists
function peerControls(agentUrl) {
  const buttons = Array.from(document.querySelectorAll("button[data-pair-url]"))
    .filter(btn => btn.getAttribute("data-pair-url") === agentUrl);
  const inputs = buttons.map(btn => btn.getAttribute("data-code-input"))
    .filter(Boolean).map(id => document.getElementById(id)).filter(Boolean);
  return buttons.concat(inputs);
}

function removePeerCards(agentUrl) {
  document.querySelectorAll("button[data-pair-url]").forEach(btn => {
    if (btn.getAttribute("data-pair-url") !== agentUrl) return;
    const row = btn.closest(".peer-row");
    if (row) row.remove();
  });
  const peers = document.getElementById("peersList");
  if (peers && !peers.querySelector(".peer-row")) {
    peers.innerHTML = '<p class="muted">' + escapeHtml(tr("cluster.no_unpaired_discovered")) + '</p>';
  }
  const existing = document.getElementById("existingPeersList");
  if (existingSearchActive && existing && !existing.querySelector(".peer-row")) {
    existing.innerHTML = '<p class="muted" style="margin-top:.6rem">' + escapeHtml(tr("cluster.no_existing_workers")) + '</p>';
  }
}

const pairingInFlight = new Set();

async function pairHost(agentUrl, inputId) {
  if (pairingInFlight.has(agentUrl)) return;
  const code = inputId ? (document.getElementById(inputId)?.value || "").trim() : "";
  const isReconnect = !inputId;
  const msg = document.getElementById("pairMsg");
  pairingInFlight.add(agentUrl);
  peerControls(agentUrl).forEach(el => { el.disabled = true; });
  msg.className = "msg";
  msg.textContent = tr(isReconnect ? "cluster.reconnecting" : "cluster.pairing", { url: agentUrl });
  try {
    const hubUrl = window.location.origin;
    await apiFetch("/api/cluster/nodes/pair", {
      method: "POST",
      body: JSON.stringify({ agent_url: agentUrl, pairing_code: code, hub_url: hubUrl }),
    });
    document.getElementById("probeResult").innerHTML = "";
    removePeerCards(agentUrl);
    msg.className = "msg ok";
    msg.textContent = tr(isReconnect ? "cluster.reconnected" : "cluster.paired", { url: agentUrl });
    pairingInFlight.delete(agentUrl);
    await loadState();
  } catch (err) {
    pairingInFlight.delete(agentUrl);
    peerControls(agentUrl).forEach(el => { el.disabled = false; });
    msg.className = "msg err";
    msg.textContent = err.message;
  }
}

async function searchExistingNodes() {
  existingSearchActive = true;
  const msg = document.getElementById("pairMsg");
  msg.className = "msg";
  msg.textContent = tr("cluster.searching_existing");
  try {
    const data = await apiFetch("/api/cluster/nodes?include_existing=true");
    renderPeers(data.discovered_peers || []);
    renderExistingPeers(data.existing_peers || []);
    msg.textContent = "";
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
}

// inline save feedback per node, kept across the re-render that follows a save
const nodeSavesInFlight = new Map();

function setNodeSaveMsg(nodeId, text, kind) {
  const msg = document.getElementById("msg_" + nodeId);
  if (!msg) return;
  msg.className = "msg" + (kind ? " " + kind : "");
  msg.textContent = text || "";
}

function nodeOverridesUnchanged(node, gpu, src, settings) {
  if (!node) return false;
  if ((node.gpu_backend || "") !== gpu) return false;
  if ((node.source_url || "").trim() !== src) return false;
  const saved = node.settings || {};
  for (const key of ["host_models_dir", "node_port"]) {
    const a = settings[key] ?? "";
    let b = saved[key] ?? "";
    // a stored default counts as "default", like the form sends it
    if (key in NODE_SETTING_DEFAULTS && b !== "" && sameSettingValue(b, NODE_SETTING_DEFAULTS[key])) b = "";
    if (!sameSettingValue(a, b)) return false;
  }
  return true;
}

function saveNodeOverrides(nodeId) {
  // one save per node at a time; a change during a save runs once more afterwards
  const running = nodeSavesInFlight.get(nodeId);
  if (running) return running.then(() => saveNodeOverrides(nodeId));
  const job = doSaveNodeOverrides(nodeId).finally(() => nodeSavesInFlight.delete(nodeId));
  nodeSavesInFlight.set(nodeId, job);
  return job;
}

async function doSaveNodeOverrides(nodeId) {
  const node = currentNodes.find(n => n.node_id === nodeId);
  const gpuEl = document.getElementById("gpu_" + nodeId);
  const srcEl = document.getElementById("src_" + nodeId);
  const card = document.querySelector('#nodesList .node-card[data-node="' + CSS.escape(nodeId) + '"]');
  if (!gpuEl || !srcEl || !card) return true;
  const roles = node ? (node.roles || []) : [];
  const gpu = gpuEl.value;
  const src = srcEl.value.trim();
  const nodeSettings = readNodeAdvancedFromCard(card);
  if (nodeOverridesUnchanged(node, gpu, src, nodeSettings)) {
    dirtyNodes.delete(nodeId);
    return true;
  }
  setNodeSaveMsg(nodeId, tr("common.saving"), "");
  try {
    const updated = await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId) + "/roles", {
      method: "PUT",
      body: JSON.stringify({ roles: roles, gpu_backend: gpu, source_url: src, settings: nodeSettings }),
    });
    dirtyNodes.delete(nodeId);
    if (node) Object.assign(node, updated);
    setNodeSaveMsg(nodeId, tr("cluster.saved_deploying"), "ok");
    await loadState();
    return true;
  } catch (err) {
    if (err.message === "Unauthorized") return false;
    setNodeSaveMsg(nodeId, err.message, "err");
    return false;
  }
}

async function flushNodeOverrides() {
  let ok = true;
  for (const nid of Array.from(dirtyNodes)) {
    if (!(await saveNodeOverrides(nid))) ok = false;
  }
  return ok;
}

async function toggleCompose(nodeId) {
  const pre = document.getElementById("compose_" + nodeId);
  if (!pre.classList.contains("hidden")) {
    pre.classList.add("hidden");
    return;
  }
  pre.textContent = tr("common.loading");
  pre.classList.remove("hidden");
  try {
    const data = await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId) + "/compose");
    pre.textContent = "# source: " + data.source_url + "\n\n" + data.compose_yml + "\n# .env\n" + data.env_file;
  } catch (err) {
    pre.textContent = tr("common.error_prefix", { err: err.message });
  }
}

async function cancelNodeDeploy(nodeId, btn) {
  if (btn) {
    btn.disabled = true;
    btn.textContent = tr("nodes.stack_canceling");
  }
  try {
    await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId) + "/cancel", { method: "POST" });
    await loadState();
  } catch (err) {
    if (btn) {
      btn.disabled = false;
      btn.textContent = tr("common.cancel");
    }
    alert(tr("cluster.cancel_deploy_failed", { err: err.message }));
  }
}

async function removeNode(nodeId) {
  if (!confirm(tr("cluster.confirm_remove_node", { node: nodeId }))) return;
  await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId), { method: "DELETE" });
  await loadState();
}

const markNodeDirty = e => {
  const card = e.target.closest(".node-card[data-node]");
  if (card) dirtyNodes.add(card.getAttribute("data-node"));
};
const onNodeEdit = e => { markNodeDirty(e); refreshNodeSummaries(); };
// typing only marks the draft dirty (so the auto-refresh keeps it); saving happens on change (select, blur, Enter)
document.getElementById("nodesList").addEventListener("input", onNodeEdit);
function isNodeOverrideField(t) {
  if (!t) return false;
  const id = t.id || "";
  return id.startsWith("gpu_") || id.startsWith("src_") || Boolean(t.hasAttribute && t.hasAttribute("data-ns"));
}
document.getElementById("nodesList").addEventListener("change", e => {
  onNodeEdit(e);
  const card = e.target.closest(".node-card[data-node]");
  if (card && isNodeOverrideField(e.target)) saveNodeOverrides(card.getAttribute("data-node"));
});
document.getElementById("nodesList").addEventListener("keydown", e => {
  if (e.key !== "Enter" || !isNodeOverrideField(e.target) || e.target.tagName !== "INPUT") return;
  const card = e.target.closest(".node-card[data-node]");
  if (!card) return;
  e.preventDefault();
  saveNodeOverrides(card.getAttribute("data-node"));
});

document.getElementById("setupSection").addEventListener("change", e => {
  const t = e.target;
  if (t.classList.contains("tree-toggle")) return;
  if (t.hasAttribute("data-ss")) return;
  setupDirty = true;
  if (t.classList.contains("feature-check")) {
    const branch = t.closest(".tree-branch");
    branch.querySelectorAll('.tree-child > input[type="checkbox"]').forEach(cb => {
      cb.checked = t.checked;
      const row = cb.closest(".tree-child");
      row.querySelectorAll("select").forEach(sel => { sel.disabled = !t.checked; });
      row.querySelectorAll(".node-multi-cb").forEach(ncb => { ncb.disabled = !t.checked; });
    });
  } else if (t.type === "checkbox" && !t.classList.contains("node-multi-cb")) {
    const row = t.closest(".tree-child");
    if (row) {
      row.querySelectorAll("select").forEach(sel => { sel.disabled = !t.checked; });
      row.querySelectorAll(".node-multi-cb").forEach(ncb => { ncb.disabled = !t.checked; });
    }
  }
  const msg = document.getElementById("setupMsg");
  msg.className = "msg";
  msg.textContent = "";
  updateSetupResourceHints();
  refreshSetupTree();
  refreshNodeSummaries();
  if (t.type === "checkbox" || (t.tagName === "SELECT" && t.classList.contains("node-select"))) saveSetupSelection();
});

function saveSetupSelection() {
  return queueAutosave("setupSelection", doSaveSetupSelection);
}

async function doSaveSetupSelection() {
  // auto-save the ticked services and their nodes so they survive leaving and reopening the page; nothing is deployed
  showAutosaveMsg("setupMsg", tr("common.saving"), "");
  try {
    await putDeferredSettings({ setup_role_assignments: plannedRoleAssignments() });
    showAutosaveMsg("setupMsg", tr("cluster.saved_apply_deploy"), "ok");
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

document.getElementById("setupSection").addEventListener("click", e => {
  const advBtn = e.target.closest(".service-adv-toggle");
  if (advBtn) {
    const service = advBtn.getAttribute("data-service-adv");
    const open = !serviceAdvOpen[service];
    serviceAdvOpen[service] = open;
    const panel = document.querySelector('#setupFeatures [data-service-adv-panel="' + CSS.escape(service) + '"]');
    if (panel) panel.classList.toggle("hidden", !open);
    advBtn.textContent = tr("cluster.advanced") + " " + (open ? "\u25be" : "\u25b8");
    advBtn.setAttribute("aria-expanded", open ? "true" : "false");
    return;
  }
  const resetBtn = e.target.closest(".service-adv-reset");
  if (resetBtn) {
    resetServiceAdvanced(resetBtn.getAttribute("data-service-adv-reset"));
    return;
  }
  const btn = e.target.closest(".tree-toggle");
  if (!btn) return;
  const fid = btn.getAttribute("data-feature");
  const children = document.querySelector('#setupFeatures .tree-children[data-feature="' + CSS.escape(fid) + '"]');
  if (!children) return;
  const expand = children.classList.contains("collapsed");
  setupExpanded[fid] = expand;
  children.classList.toggle("collapsed", !expand);
  btn.textContent = expand ? "\u25be" : "\u25b8";
  btn.setAttribute("aria-expanded", expand ? "true" : "false");
});

document.getElementById("setupSuggestBtn").addEventListener("click", async () => {
  const msg = document.getElementById("setupMsg");
  msg.className = "msg";
  msg.textContent = tr("cluster.suggesting");
  const state = readSetupState();
  const checked = allServiceIds().filter(rid => state[rid] && state[rid].checked);
  if (!checked.length) {
    msg.className = "msg err";
    msg.textContent = tr("cluster.check_services_first");
    return;
  }
  try {
    const plan = await apiFetch("/api/cluster/plan", {
      method: "POST",
      body: JSON.stringify({ roles: checked, models: readSelectedModels() }),
    });
    Object.entries(plan.role_assignments || {}).forEach(([rid, nid]) => {
      const el = document.getElementById("svcnode_" + rid);
      if (!el) return;
      if (el.classList.contains("node-multi-select")) {
        const chosen = new Set(Array.isArray(nid) ? nid : (nid ? [nid] : []));
        el.querySelectorAll("input.node-multi-cb").forEach(cb => { cb.checked = chosen.has(cb.value); });
      } else if (nid) {
        el.value = Array.isArray(nid) ? (nid[0] || "") : nid;
      }
    });
    setupDirty = true;
    refreshSetupTree();
    refreshNodeSummaries();
    saveSetupSelection();
    msg.className = "msg" + (plan.fits_all === false ? " err" : " ok");
    msg.textContent = plan.fits_all === false
      ? tr("cluster.suggestion_over_capacity")
      : tr("cluster.suggestion_filled");
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("setupApplyBtn").addEventListener("click", async () => {
  const msg = document.getElementById("setupMsg");
  msg.className = "msg";
  const assignments = plannedRoleAssignments();
  const missing = Object.keys(assignments).filter(rid => {
    const val = assignments[rid];
    return Array.isArray(val) ? val.length === 0 : !val;
  });
  if (missing.length) {
    msg.className = "msg err";
    msg.textContent = tr("cluster.choose_node_for", { services: missing.map(serviceLabel).join(", ") });
    return;
  }
  msg.textContent = tr("cluster.applying");
  const active = document.activeElement;
  if (active && active !== document.body && typeof active.blur === "function") active.blur();
  await flushAutosaves();
  if (!(await flushNodeOverrides())) {
    msg.className = "msg err";
    msg.textContent = tr("cluster.node_override_not_saved");
    return;
  }
  try {
    if (settingsDirty && !(await saveAdvancedSettings())) {
      msg.className = "msg err";
      msg.textContent = tr("cluster.settings_not_saved");
      return;
    }
    if (cloudflareDirty && !(await saveCloudflareSetup())) {
      msg.className = "msg err";
      msg.textContent = tr("cluster.cloudflare_not_saved");
      return;
    }
    if (nomadDirty && !(await saveNomadSetup())) {
      msg.className = "msg err";
      msg.textContent = tr("cluster.nomad_not_saved");
      return;
    }
    if (matrixDirty && !(await saveMatrixSetup())) {
      msg.className = "msg err";
      msg.textContent = tr("cluster.matrix_not_saved");
      return;
    }
    if (protonmailDirty && !(await saveProtonmailSetup())) {
      msg.className = "msg err";
      msg.textContent = tr("cluster.protonmail_not_saved");
      return;
    }
    const res = await apiFetch("/api/cluster/plan/apply", {
      method: "POST",
      body: JSON.stringify({ role_assignments: assignments, models: readSelectedModels(), nomad: readNomadSetup(), service_settings: readServiceAdvanced() }),
    });
    setupDirty = false;
    nomadDirty = false;
    serviceAdvDirty = false;
    dirtyNodes.clear();
    msg.className = "msg ok";
    const count = (res.updated_nodes || []).length;
    msg.textContent = count ? tr("cluster.queued_changes", { count: count }) : tr("cluster.no_changes_needed");
    await loadState();
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});


// #339 Matrix: the self-hosted homeserver (cluster settings, deployed with Apply & Deploy) and the account the hub uses
// (hub settings, used at once)
let matrixDirty = false;
let matrixAccount = {};
function renderMatrixSetup(adv) {
  if (matrixDirty) return;
  document.getElementById("matrixEnabled").checked = (adv.matrix_enabled || "false") === "true";
  document.getElementById("matrixServerName").value = adv.matrix_server_name || "rueckgrat.local";
  document.getElementById("matrixPort").value = adv.matrix_port ?? 6167;
  loadMatrixAccount();
}
async function loadMatrixAccount() {
  try {
    matrixAccount = await apiFetch("/api/cluster/matrix");
  } catch (err) {
    return;
  }
  if (matrixDirty) return;
  document.getElementById("matrixHomeserver").value = matrixAccount.homeserver_url || "";
  document.getElementById("matrixUser").value = matrixAccount.user || "";
  const pw = document.getElementById("matrixPassword");
  pw.value = "";
  pw.placeholder = matrixAccount.password_set ? "****************" : "";
  const tok = document.getElementById("matrixAccessToken");
  tok.value = "";
  tok.placeholder = matrixAccount.access_token_set ? "****************" : tr("cluster.matrix_access_token_placeholder");
  document.getElementById("matrixAllowedUsers").value = matrixAccount.allowed_users || "";
  const info = document.getElementById("matrixInfo");
  const parts = [];
  if (matrixAccount.service_enabled) {
    parts.push(tr("cluster.matrix_clients_hint", { port: matrixAccount.port || 6167, server: matrixAccount.server_name || "" }));
    if (matrixAccount.registration_token) parts.push(tr("cluster.matrix_registration_token", { token: matrixAccount.registration_token }));
  } else if (document.getElementById("matrixEnabled").checked) {
    parts.push(tr("cluster.saved_apply_deploy"));
  }
  info.textContent = parts.join(" ");
  testMatrix();
}
async function testMatrix() {
  const out = document.getElementById("matrixStatus");
  try {
    const st = await apiFetch("/api/cluster/matrix/test", { method: "POST" });
    if (!st.enabled) out.textContent = "";
    else if (!st.reachable) out.textContent = tr("cluster.matrix_unreachable", { homeserver: st.homeserver });
    else if (st.error) out.textContent = tr("cluster.matrix_login_failed", { reason: st.error });
    else if (!st.configured) out.textContent = tr("cluster.matrix_no_account");
    else out.textContent = tr("cluster.matrix_connected", { user: st.user_id, rooms: st.rooms });
  } catch (err) {
    out.textContent = "";
  }
}
function saveMatrixSetup() {
  return queueAutosave("matrix", doSaveMatrixSetup);
}
async function doSaveMatrixSetup() {
  if (!matrixDirty) return true;
  const val = id => (document.getElementById(id).value || "").trim();
  showAutosaveMsg("setupMsg", tr("common.saving"), "");
  try {
    await putDeferredSettings({ advanced: {
      matrix_enabled: document.getElementById("matrixEnabled").checked ? "true" : "false",
      matrix_server_name: val("matrixServerName"),
      matrix_port: val("matrixPort"),
    } });
    const account = { homeserver_url: val("matrixHomeserver"), user: val("matrixUser"), allowed_users: val("matrixAllowedUsers") };
    if (document.getElementById("matrixPassword").value) account.password = document.getElementById("matrixPassword").value;
    if (val("matrixAccessToken")) account.access_token = val("matrixAccessToken");
    await apiFetch("/api/cluster/matrix", { method: "PUT", body: JSON.stringify(account) });
    matrixDirty = false;
    showAutosaveMsg("setupMsg", tr("cluster.saved_apply_deploy"), "ok");
    await loadState();
    await loadMatrixAccount();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}
["matrixEnabled", "matrixServerName", "matrixPort", "matrixHomeserver", "matrixUser", "matrixPassword", "matrixAccessToken", "matrixAllowedUsers"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  ["input", "change"].forEach(evt => el.addEventListener(evt, () => { matrixDirty = true; }));
  el.addEventListener("change", () => {
    if ((id === "matrixPassword" || id === "matrixAccessToken") && !(el.value || "").trim()) return;
    saveMatrixSetup();
  });
  el.addEventListener("keydown", e => { if (e.key === "Enter" && el.tagName === "INPUT") { e.preventDefault(); el.blur(); } });
});
let protonmailDirty = false;
let protonmailAccountLoaded = false;
function updateProtonmailFields() {
  const on = document.getElementById("protonmailEnabled").checked;
  const hasAccount = Boolean(val("protonmailHubAddress"));
  const fields = document.getElementById("protonmailFields");
  if (fields) fields.classList.toggle("open", on || hasAccount);
  const info = document.getElementById("protonmailInfo");
  if (info) {
    info.textContent = on ? tr("cluster.protonmail_init_hint") : "";
  }
}
function renderProtonmailSetup(adv) {
  if (!protonmailDirty) {
    document.getElementById("protonmailEnabled").checked = (adv.protonmail_enabled || "false") === "true";
    setVal("protonmailImapPort", adv.protonmail_imap_port != null ? adv.protonmail_imap_port : 1143);
    setVal("protonmailSmtpPort", adv.protonmail_smtp_port != null ? adv.protonmail_smtp_port : 1025);
  }
  updateProtonmailFields();
  if (!protonmailAccountLoaded) loadProtonmailAccount();
}
async function loadProtonmailAccount() {
  try {
    const info = await apiFetch("/api/cluster/protonmail");
    protonmailAccountLoaded = true;
    if (!protonmailDirty) {
      setVal("protonmailHubAddress", info.hub_address || "");
      setVal("protonmailAlertRecipient", info.alert_recipient || "");
      const pw = document.getElementById("protonmailHubPassword");
      if (pw) {
        pw.value = "";
        pw.placeholder = info.hub_password_set ? tr("cluster.protonmail_secret_saved") : "";
      }
    }
    updateProtonmailFields();
    const st = document.getElementById("protonmailStatus");
    if (!st) return;
    if (!info.hub_address || !info.hub_password_set) {
      st.textContent = "";
      return;
    }
    st.textContent = tr("cluster.protonmail_checking");
    const res = await apiFetch("/api/cluster/protonmail/test", { method: "POST" });
    if (res.ok) {
      st.textContent = tr("cluster.protonmail_connected", { address: res.address, messages: res.messages, unread: res.unread });
    } else {
      st.textContent = tr("cluster.protonmail_not_connected", { error: res.error || "" });
    }
  } catch (err) {
    const st = document.getElementById("protonmailStatus");
    if (st) st.textContent = "";
  }
}
async function saveProtonmailSetup() {
  try {
    const on = document.getElementById("protonmailEnabled").checked;
    const imapPort = Number(val("protonmailImapPort") || 1143);
    const smtpPort = Number(val("protonmailSmtpPort") || 1025);
    await apiFetch("/api/cluster/settings", { method: "PUT", body: JSON.stringify({
      advanced: {
        protonmail_enabled: on ? "true" : "false",
        protonmail_imap_port: imapPort,
        protonmail_smtp_port: smtpPort,
      }
    }) });
    const account = {
      hub_address: val("protonmailHubAddress"),
      alert_recipient: val("protonmailAlertRecipient"),
    };
    if (document.getElementById("protonmailHubPassword").value) {
      account.hub_password = document.getElementById("protonmailHubPassword").value;
    }
    await apiFetch("/api/cluster/protonmail", { method: "PUT", body: JSON.stringify(account) });
    protonmailDirty = false;
    showAutosaveMsg("setupMsg", tr("cluster.saved_apply_deploy"), "ok");
    await loadState();
    await loadProtonmailAccount();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}
["protonmailEnabled", "protonmailImapPort", "protonmailSmtpPort", "protonmailHubAddress", "protonmailHubPassword", "protonmailAlertRecipient"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  ["input", "change"].forEach(evt => el.addEventListener(evt, () => { protonmailDirty = true; }));
  el.addEventListener("change", () => {
    if (id === "protonmailHubPassword" && !(el.value || "").trim()) return;
    saveProtonmailSetup();
  });
  el.addEventListener("keydown", e => { if (e.key === "Enter" && el.tagName === "INPUT") { e.preventDefault(); el.blur(); } });
});
let cloudflareDirty = false;
let savedCloudflareNodeId = "";
let savedLocalSourceNodeId = "";
function renderLocalSourceNodeOptions(nodes) {
  const sel = document.getElementById("setLocalSourceNodeId");
  if (!sel) return;
  const list = nodes || [];
  const hub = list.find(isHubNode);
  const previous = settingsDirty ? sel.value : savedLocalSourceNodeId;
  const hubLabel = hub ? ((hub.hostname || hub.ip || "Hub") + " (Hub)") : "Hub";
  const options = ['<option value="">' + escapeHtml(hubLabel) + '</option>'];
  for (const n of list) {
    if (isHubNode(n)) continue;
    const name = n.hostname || n.node_id;
    const label = n.ip && n.ip !== name ? (name + " (" + n.ip + ")") : name;
    options.push('<option value="' + escapeHtml(n.node_id) + '">' + escapeHtml(label) + '</option>');
  }
  sel.innerHTML = options.join("");
  const wanted = previous && !(hub && previous === hub.node_id) ? previous : "";
  sel.value = wanted;
  if (sel.value !== wanted) sel.value = "";
}
function updateLocalSourceBadge() {
  const dirEl = document.getElementById("setLocalSourceDir");
  const nodeEl = document.getElementById("setLocalSourceNodeId");
  const badge = document.getElementById("localSourceBadge");
  const clearBtn = document.getElementById("clearLocalSourceBtn");
  if (!dirEl || !badge) return;
  const dir = (dirEl.value || "").trim();
  if (clearBtn) clearBtn.classList.toggle("hidden", !dir);
  if (!dir) {
    badge.classList.add("hidden");
    badge.textContent = "";
    return;
  }
  const selectedOpt = nodeEl && nodeEl.selectedOptions && nodeEl.selectedOptions[0];
  const nodeLabel = selectedOpt ? selectedOpt.textContent : tr("cluster.hub_option");
  badge.textContent = tr("cluster.local_source_active", { path: nodeLabel + ":" + dir });
  badge.classList.remove("hidden");
}
function clearLocalSourceDir() {
  const dirEl = document.getElementById("setLocalSourceDir");
  if (!dirEl) return;
  dirEl.value = "";
  settingsDirty = true;
  updateLocalSourceBadge();
  saveAdvancedSettings();
}
function isHubNode(n) {
  return n.mode === "hub" || (n.roles || []).includes("hub");
}
function renderCloudflareNodeOptions(nodes) {
  const sel = document.getElementById("advCfNodeId");
  if (!sel) return;
  const list = nodes || [];
  const hub = list.find(isHubNode);
  // keep an unsaved choice while the user edits; otherwise show the saved node
  const previous = cloudflareDirty ? sel.value : savedCloudflareNodeId;
  const hubLabel = hub ? ((hub.hostname || hub.ip || "Hub") + " (Hub)") : "Hub";
  const options = ['<option value="">' + escapeHtml(hubLabel) + '</option>'];
  for (const n of list) {
    if (isHubNode(n)) continue;
    const name = n.hostname || n.node_id;
    const label = n.ip && n.ip !== name ? (name + " (" + n.ip + ")") : name;
    options.push('<option value="' + escapeHtml(n.node_id) + '">' + escapeHtml(label) + '</option>');
  }
  sel.innerHTML = options.join("");
  // "" and the hub node's own id both mean the hub; a node that is gone falls back to the hub
  const wanted = previous && !(hub && previous === hub.node_id) ? previous : "";
  sel.value = wanted;
  if (sel.value !== wanted) sel.value = "";
}
function updateCloudflareFields() {
  document.getElementById("cfFields").classList.toggle("hidden", !document.getElementById("advCfEnabled").checked);
}
function readCloudflareSetup() {
  const val = id => (document.getElementById(id)?.value || "").trim();
  const advanced = {
    cloudflare_enabled: document.getElementById("advCfEnabled").checked ? "true" : "false",
    cloudflare_hostname: val("advCfHostname"),
    cloudflare_node_id: val("advCfNodeId"),
  };
  // blank token keeps the stored one
  if (val("advCfToken")) advanced.cloudflare_tunnel_token = val("advCfToken");
  return advanced;
}
["advCfEnabled", "advCfHostname", "advCfNodeId", "advCfToken"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  ["input", "change"].forEach(evt => el.addEventListener(evt, () => { cloudflareDirty = true; updateCloudflareFields(); }));
  el.addEventListener("change", () => {
    // a blank token keeps the stored one; only a typed token is saved
    if (id === "advCfToken" && !(el.value || "").trim()) return;
    saveCloudflareSetup();
  });
  el.addEventListener("keydown", e => { if (e.key === "Enter" && el.tagName === "INPUT") { e.preventDefault(); el.blur(); } });
});

function saveCloudflareSetup() {
  return queueAutosave("cloudflare", doSaveCloudflareSetup);
}

async function doSaveCloudflareSetup() {
  if (!cloudflareDirty) return true;
  const tokenInput = document.getElementById("advCfToken");
  const typedToken = ((tokenInput && tokenInput.value) || "").trim();
  showAutosaveMsg("setupMsg", tr("common.saving"), "");
  try {
    await putDeferredSettings({ advanced: readCloudflareSetup() });
    cloudflareDirty = false;
    if (tokenInput && typedToken) tokenInput.value = "";
    showAutosaveMsg("setupMsg", tr("cluster.saved_apply_deploy"), "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

["nomadEnabled", "nomadUrl", "nomadMeiliPort"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  ["input", "change"].forEach(evt => el.addEventListener(evt, () => { nomadDirty = true; updateNomadFields(); }));
  el.addEventListener("change", () => { saveNomadSetup(); });
  el.addEventListener("keydown", e => { if (e.key === "Enter" && el.tagName === "INPUT") { e.preventDefault(); el.blur(); } });
});

function nomadSetupAdvanced() {
  const nomad = readNomadSetup();
  return {
    nomad_enabled: nomad.enabled ? "true" : "false",
    nomad_url: nomad.url || "",
    nomad_meilisearch_port: nomad.meilisearch_port || "",
  };
}

function saveNomadSetup() {
  return queueAutosave("nomad", doSaveNomadSetup);
}

async function doSaveNomadSetup() {
  if (!nomadDirty) return true;
  const advanced = nomadSetupAdvanced();
  if (advanced.nomad_enabled === "true" && !advanced.nomad_url) {
    // not saveable yet; Apply & Deploy asks for the address
    return true;
  }
  showAutosaveMsg("setupMsg", tr("common.saving"), "");
  try {
    await putDeferredSettings({ advanced: advanced });
    nomadDirty = false;
    showAutosaveMsg("setupMsg", tr("cluster.saved_apply_deploy"), "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

function saveSetupModelsAndServices(what) {
  return queueAutosave("setupValues", () => doSaveSetupModelsAndServices(what));
}

async function doSaveSetupModelsAndServices(what) {
  const body = {};
  if (what !== "services") body.models = readSelectedModels();
  if (what !== "models") body.service_settings = readServiceAdvanced();
  showAutosaveMsg("setupMsg", tr("common.saving"), "");
  try {
    const saved = await putDeferredSettings(body);
    if (what !== "models") {
      serviceAdvDirty = false;
      serviceSettings = (saved && saved.service_settings) || serviceSettings;
    }
    showAutosaveMsg("setupMsg", tr("cluster.saved_apply_deploy"), "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

["input", "change"].forEach(evt => {
  document.getElementById("setupSection").addEventListener(evt, e => {
    const t = e.target;
    if (t.hasAttribute && t.hasAttribute("data-ss")) serviceAdvDirty = true;
    if (evt === "change" && t.getAttribute && (t.getAttribute("data-model-slot") === "llama" || t.getAttribute("data-model-slot") === "instruct_llama")) {
      updateServiceTuningDefaults(t.getAttribute("data-model-slot"));
    }
    if (evt === "change" && t.getAttribute && t.getAttribute("data-model-slot")) saveSetupModelsAndServices("models");
    if (evt === "change" && t.hasAttribute && t.hasAttribute("data-ss")) saveSetupModelsAndServices("services");
  });
  document.getElementById("setupSection").addEventListener("keydown", e => {
    const t = e.target;
    if (e.key === "Enter" && t && t.tagName === "INPUT" && t.hasAttribute("data-ss")) { e.preventDefault(); t.blur(); }
  });
});

document.getElementById("refreshBtn").addEventListener("click", () => loadState());

function nodeLabels(list) {
  return (list || []).map(n => n.hostname || n.node_id || "?").join(", ");
}

document.getElementById("exportSettingsBtn").addEventListener("click", async () => {
  const msg = document.getElementById("backupMsg");
  msg.className = "msg";
  msg.textContent = tr("cluster.exporting");
  try {
    const includeSecrets = document.getElementById("exportIncludeSecrets").checked;
    const headers = { "Accept": "application/json" };
    const token = getToken();
    if (token) headers["Authorization"] = "Bearer " + token;
    const res = await fetch("/api/cluster/settings/export" + (includeSecrets ? "?include_secrets=true" : ""), { headers: headers });
    if (res.status === 401) { setToken(""); showLogin(); throw new Error("Unauthorized"); }
    if (!res.ok) throw new Error(tr("cluster.export_failed", { status: res.status }));
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "rueckgrat-cluster-settings.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    msg.className = "msg ok";
    msg.textContent = includeSecrets
      ? tr("cluster.exported_with_secrets")
      : tr("cluster.exported_without_secrets");
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("importSettingsBtn").addEventListener("click", () => {
  document.getElementById("importSettingsFile").click();
});

document.getElementById("importSettingsFile").addEventListener("change", async (event) => {
  const input = event.target;
  const file = input.files && input.files[0];
  input.value = "";
  if (!file) return;
  const msg = document.getElementById("backupMsg");
  msg.className = "msg";
  msg.textContent = tr("cluster.importing", { file: file.name });
  let parsedDocument;
  try {
    parsedDocument = JSON.parse(await file.text());
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = tr("cluster.not_valid_json", { file: file.name });
    return;
  }
  try {
    const res = await apiFetch("/api/cluster/settings/import", { method: "POST", body: JSON.stringify(parsedDocument) });
    setupDirty = false;
    nomadDirty = false;
    cloudflareDirty = false;
    matrixDirty = false;
    dirtyNodes.clear();
    await loadState();
    const lines = [tr("cluster.imported_from", { file: file.name })];
    lines.push(tr("cluster.updated_nodes", { nodes: nodeLabels(res.matched_nodes) || tr("common.opt_none") }));
    if ((res.unmatched_nodes || []).length) {
      lines.push(tr("cluster.unmatched_nodes", { nodes: nodeLabels(res.unmatched_nodes) }));
    }
    if ((res.secrets_preserved || []).length) {
      lines.push(tr("cluster.kept_secrets", { secrets: res.secrets_preserved.join(", ") }));
    }
    lines.push(tr("cluster.import_not_deployed"));
    msg.className = (res.unmatched_nodes || []).length ? "msg" : "msg ok";
    msg.innerHTML = lines.map(escapeHtml).join("<br>");
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = tr("cluster.import_failed", { err: err.message });
  }
});

document.getElementById("settingsForm").addEventListener("input", e => { if (e.target && e.target.id === "advAllowInternetHubManager") return; if (e.target && e.target.classList.contains("source-branch-picker")) return; settingsDirty = true; updateLocalSourceBadge(); });
document.getElementById("settingsForm").addEventListener("change", e => {
  // password fields save only when a new value was typed (blank keeps the stored secret)
  if (e.target && e.target.type === "password" && !(e.target.value || "").trim()) return;
  if (e.target && e.target.id === "advAllowInternetHubManager") return;   // saved on its own, see below
  if (e.target && e.target.classList.contains("source-branch-picker")) return;   // #337 saves the picked branch itself
  saveAdvancedSettings();
});
document.getElementById("settingsForm").addEventListener("keydown", e => {
  if (e.key !== "Enter" || !e.target || e.target.tagName !== "INPUT") return;
  e.preventDefault();
  e.target.blur();
});
document.getElementById("settingsForm").addEventListener("submit", e => { e.preventDefault(); saveAdvancedSettings(); });

function saveAdvancedSettings() {
  return queueAutosave("settings", doSaveAdvancedSettings);
}

// #326 LAN-only Hub Management: the switch saves immediately on change and counts at once, no deploy needed
document.getElementById("advAllowInternetHubManager").addEventListener("change", () => {
  queueAutosave("internetHubManager", doSaveInternetHubManager);
});

async function doSaveInternetHubManager() {
  const box = document.getElementById("advAllowInternetHubManager");
  showAutosaveMsg("internetHubManagerMsg", tr("common.saving"), "");
  try {
    const saved = await putDeferredSettings({ allow_internet_hub_manager: box.checked });
    box.checked = saved.allow_internet_hub_manager === true;
    showAutosaveMsg("internetHubManagerMsg", box.checked ? tr("cluster.saved_internet_allowed") : tr("cluster.saved_lan_only"), "ok");
    return true;
  } catch (err) {
    showAutosaveMsg("internetHubManagerMsg", err.message, "err");
    return false;
  }
}

async function doSaveAdvancedSettings() {
  if (!settingsDirty) return true;
  showAutosaveMsg("settingsMsg", tr("common.saving"), "");
  const val = id => (document.getElementById(id)?.value || "").trim();
  const advanced = {
    signup_mode: val("advSignupMode"),
    hub_port: val("advHubPort"),
    hub_docs: val("advHubDocs"),
    hub_fetch_allow: val("advHubFetchAllow"),
    maintenance_start: val("advMaintStart"),
    maintenance_end: val("advMaintEnd"),
    maintenance_batch: val("advMaintBatch"),
    maintenance_interval: val("advMaintInterval"),
    maintenance_small_batch: val("advMaintSmallBatch"),
    tasks_max: val("advTasksMax"),
    tasks_min_interval: val("advTasksMinInterval"),
    file_share: val("advFileShare"),
    file_share_exclude: val("advFileShareExclude"),
    smb_port: val("advSmbPort"),
    job_worker_calls: val("advJobCalls"),
    job_worker_minutes: val("advJobMinutes"),
    job_worker_json: val("advJobJson"),
    sandbox_runtime: val("advSandboxRuntime"),
    sandbox_idle_minutes: val("advSandboxIdle"),
    sandbox_backup_max_mb: val("advSandboxBackupMb"),
    index_max_kb: val("advIndexMaxKb"),
    camera_detection: val("advCamDetection"),
    go2rtc_api_port: val("advGo2rtcPort"),
    storage_camera_days: val("advStorCamDays"),
    storage_camera_max_mb: val("advStorCamMb"),
    storage_chats_days: val("advStorChatsDays"),
    storage_chats_max_mb: val("advStorChatsMb"),
    storage_transcripts_days: val("advStorTranscriptsDays"),
    storage_transcripts_max_mb: val("advStorTranscriptsMb"),
    storage_analytics_days: val("advStorAnalyticsDays"),
    storage_analytics_max_mb: val("advStorAnalyticsMb"),
    storage_calendar_days: val("advStorCalendarDays"),
    storage_calendar_max_mb: val("advStorCalendarMb"),
    storage_memories_days: val("advStorMemoriesDays"),
    storage_memories_max_mb: val("advStorMemoriesMb"),
    storage_sandbox_days: val("advStorSandboxDays"),
    storage_sandbox_max_mb: val("advStorSandboxMb"),
    storage_map_tiles_days: val("advStorMapTilesDays"),
    storage_map_tiles_max_mb: val("advStorMapTilesMb"),
    storage_warn_free_pct: val("advStorWarnPct"),
    storage_warn_free_gb: val("advStorWarnGb"),
    caddy_enabled: val("advCaddyEnabled"),
    caddy_https_port: val("advCaddyHttpsPort"),
    caddy_http_port: val("advCaddyHttpPort"),
    caddy_host: val("advCaddyHost"),
    caddy_extra_hosts: val("advCaddyExtraHosts"),
  };
  const hfInput = document.getElementById("advHfToken");
  const hfVal = val("advHfToken");
  if (hfVal) advanced.hf_token = hfVal;
  try {
    await putDeferredSettings({
      default_source_url: val("setSourceUrl"),
      local_source_node_id: val("setLocalSourceNodeId"),
      local_source_dir: val("setLocalSourceDir"),
      advanced: advanced,
    });
    settingsDirty = false;
    if (hfInput && hfVal) hfInput.value = "";
    showAutosaveMsg("settingsMsg", tr("cluster.saved_apply_deploy"), "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("settingsMsg", err.message, "err");
    return false;
  }
}

document.getElementById("probeForm").addEventListener("submit", async e => {
  e.preventDefault();
  const url = document.getElementById("probeUrl").value.trim();
  const msg = document.getElementById("pairMsg");
  msg.className = "msg";
  msg.textContent = tr("cluster.probing", { url: url });
  try {
    const info = await apiFetch("/api/cluster/nodes/probe", {
      method: "POST",
      body: JSON.stringify({ agent_url: url }),
    });
    document.getElementById("probeResult").innerHTML = renderPeerCard(info, "probe");
    msg.textContent = "";
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("searchExistingBtn").addEventListener("click", searchExistingNodes);

// #331 buttons of the rendered node and peer cards: their ids and urls go into data attributes (HTML-escaped),
// not into inline onclick JavaScript strings, where an escaped quote would be decoded back before it runs
document.addEventListener("click", e => {
  const btn = e.target.closest("button");
  if (!btn) return;
  if (btn.hasAttribute("data-pair-url")) pairHost(btn.getAttribute("data-pair-url"), btn.getAttribute("data-code-input"));
  else if (btn.hasAttribute("data-cancel-node")) cancelNodeDeploy(btn.getAttribute("data-cancel-node"), btn);
  else if (btn.hasAttribute("data-update-node")) updateAgents(btn.getAttribute("data-update-node"));
  else if (btn.hasAttribute("data-remove-node")) removeNode(btn.getAttribute("data-remove-node"));
  else if (btn.hasAttribute("data-compose-node")) toggleCompose(btn.getAttribute("data-compose-node"));
});


// #337 branch pickers next to the source fields: pick a GitHub branch of tanzfisch/Rueckgrat instead of typing its tarball URL
let sourceBranches = [];
let sourceBranchesAvailable = false;
let sourceBranchesLoaded = false;
let sourceBranchesTimer = null;

function sourceBranchPickerHtml(inputId) {
  return '<select class="source-branch-picker" data-source-input="' + escapeHtml(inputId) + '" aria-label="' + escapeHtml(tr("cluster.branch_picker")) + '"' +
    (sourceBranchesAvailable ? '' : ' disabled') + '>' + sourceBranchOptionsHtml() + '</select>';
}

function sourceBranchOptionsHtml() {
  return '<option value="">' + escapeHtml(tr("cluster.branch_picker")) + '</option>' +
    sourceBranches.map(b => '<option value="' + escapeHtml(b.source_url) + '">' + escapeHtml(b.name) + '</option>').join("");
}

function updateSourceBranchPickers() {
  document.querySelectorAll("select.source-branch-picker").forEach(sel => {
    if (sel.getAttribute("data-branch-count") !== String(sourceBranches.length)) {
      sel.innerHTML = sourceBranchOptionsHtml();
      sel.setAttribute("data-branch-count", String(sourceBranches.length));
    }
    const input = document.getElementById(sel.getAttribute("data-source-input"));
    const value = input ? input.value.trim() : "";
    const match = sourceBranches.find(b => b.source_url === value);
    sel.value = match ? match.source_url : "";
    sel.disabled = !sourceBranchesAvailable;
  });
  document.querySelectorAll(".source-branch-hint").forEach(hint => {
    hint.classList.toggle("hidden", !sourceBranchesLoaded || sourceBranchesAvailable);
  });
}

async function loadSourceBranches() {
  clearTimeout(sourceBranchesTimer);
  try {
    const data = await apiFetch("/api/cluster/source-branches");
    sourceBranchesAvailable = !!data.available && Array.isArray(data.branches) && data.branches.length > 0;
    sourceBranches = sourceBranchesAvailable ? data.branches : [];
  } catch (err) {
    if (err.message === "Unauthorized") return;
    sourceBranchesAvailable = false;
    sourceBranches = [];
  }
  sourceBranchesLoaded = true;
  updateSourceBranchPickers();
  // try again sooner while GitHub cannot be reached (or the Hub simulates offline)
  sourceBranchesTimer = setTimeout(loadSourceBranches, sourceBranchesAvailable ? 300000 : 60000);
}

function onSourceBranchPicked(sel) {
  const input = document.getElementById(sel.getAttribute("data-source-input"));
  if (!input || !sel.value) return;
  input.value = sel.value;
  if (input.id === "setSourceUrl") {
    settingsDirty = true;
    saveAdvancedSettings();
  } else if (input.id.startsWith("src_")) {
    const card = sel.closest(".node-card[data-node]");
    if (!card) return;
    dirtyNodes.add(card.getAttribute("data-node"));
    saveNodeOverrides(card.getAttribute("data-node"));
  }
}

document.addEventListener("change", e => {
  if (e.target && e.target.classList && e.target.classList.contains("source-branch-picker")) onSourceBranchPicked(e.target);
});
document.addEventListener("input", e => {
  if (e.target && (e.target.id === "setSourceUrl" || (e.target.id || "").startsWith("src_"))) updateSourceBranchPickers();
});

window.onHubLogin = () => { loadState(); loadSourceBranches(); };
setInterval(() => { if (getToken()) loadState(true); }, 5000);
setInterval(updateDeployElapsed, 1000);
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    # Two-line field labels must not push their input below the inputs of single-line fields in the same row.
    _STYLES = """
  .grid, .adv-grid { align-items: end; }
  /* NOMAD (Offline Knowledge): host/URL gets the room, Meilisearch port stays compact, labels on one line */
  .nomad-fields { display: flex; flex-wrap: wrap; gap: .6rem; align-items: end; margin-top: .6rem; }
  .nomad-fields > .field { justify-content: flex-end; }
  .nomad-fields > .field > input { width: 100%; box-sizing: border-box; }
  .nomad-fields > .nomad-url-field { flex: 1 1 360px; min-width: 0; }
  .nomad-fields > .nomad-port-field { flex: 0 0 150px; }
  .nomad-fields > .field[style] { flex: 1 1 100%; }
  .nomad-fields > .cf-host-field { flex: 1 1 260px; min-width: 0; }
  .nomad-fields > .cf-addr-field { flex: 0 1 220px; min-width: 150px; }
  .nomad-fields > .cf-addr-field > select { width: 100%; box-sizing: border-box; }
  .nomad-fields > .cf-token-field { flex: 1 1 300px; min-width: 0; }
  .grid > .field, .adv-grid > .field { justify-content: flex-end; }
  .autosave-msg { transition: opacity .6s ease; }
  .autosave-msg.faded { opacity: 0; }
  /* Advanced sections: roomier columns so long labels and placeholders are not cut off; auto-fill keeps a lone field at column width */
  .adv-grid { grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: .8rem 1rem; align-items: end; }
  .adv-grid > .field { justify-content: flex-end; }
  .adv-grid > .field > input, .adv-grid > .field > select { width: 100%; box-sizing: border-box; }
  .adv-grid > .field-span2 { grid-column: span 2; }
  @media (max-width: 560px) { .adv-grid > .field-span2 { grid-column: auto; } }
  /* Storage & retention: one row per topic, the topic name beside its age and size inputs in two shared columns */
  .storage-limits { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) minmax(0, 1fr); gap: .55rem 1rem; align-items: center; margin-top: .65rem; }
  .storage-limits-head, .storage-limits-row { display: contents; }
  .storage-limits-head > span { font-size: .82rem; color: var(--muted); }
  .storage-limits-topic { font-size: .88rem; color: var(--text); }
  .storage-limits-row > .field > input { width: 100%; box-sizing: border-box; }
  /* column headers name the inputs on wide screens; each input keeps its own label for narrow screens and screen readers */
  .storage-limits-label { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  .storage-limits-unit { position: static; width: auto; height: auto; overflow: visible; clip-path: none; }
  .storage-limits-warn { display: grid; grid-template-columns: subgrid; grid-column: 1 / -1; align-items: end; margin-top: .35rem; padding-top: .8rem; border-top: 1px solid var(--border); }
  @media (max-width: 720px) {
    .storage-limits { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .storage-limits-head { display: none; }
    .storage-limits-topic { grid-column: 1 / -1; }
    .storage-limits-label { position: static; width: auto; height: auto; overflow: visible; clip-path: none; white-space: normal; }
  }
  /* checkbox option on its own full-width row below the inputs */
  .adv-check { margin-top: .9rem; display: flex; flex-direction: column; gap: .25rem; align-items: flex-start; }
  .adv-check-row { display: flex; flex-direction: row; align-items: center; gap: .45rem; font-size: .9rem; color: var(--text); cursor: pointer; }
  .adv-check-row > input[type=checkbox] { width: auto; margin: 0; }
  a.peer-url { color: inherit; text-decoration: underline; text-underline-offset: 2px; }
  a.peer-url:hover { color: var(--text); }
  /* the source URL shares its row with the branch picker, so it gets the full row and the URL stays readable */
  .grid > .field-source { grid-column: 1 / -1; }
  @media (max-width: 560px) { .grid > .field-source { grid-column: auto; } }
  /* #337 branch picker next to a source URL field */
  .source-picker-row { gap: .4rem; align-items: center; flex-wrap: wrap; }
  .source-picker-row > input { flex: 1 1 220px; min-width: 0; }
  select.source-branch-picker { flex: 0 1 220px; max-width: 100%; }
  .source-branch-hint { font-size: .8rem; }
"""

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="cluster",
            styles=self._STYLES,
            title="Cluster",
            title_key="nav.cluster",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            script=self._SCRIPT,
        )
