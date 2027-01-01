const CARD_VERSION = "2.5.1-beta.1";

function escapeHtmlText(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function sanitizeArtworkUrl(rawUrl) {
  if (typeof rawUrl !== 'string') return '';
  const trimmed = rawUrl.trim();
  if (!trimmed) return '';
  if (!/^(\/|https?:\/\/|data:image\/)/i.test(trimmed)) return '';
  return trimmed.replace(/[\r\n"'()\\]/g, encodeURIComponent);
}

class Control4Card extends HTMLElement {
  setConfig(config) {
    // Make a shallow copy because HA freezes the config object,
    // which throws "Cannot add property favorites, object is not extensible"
    this._config = { ...config };
    
    // Load favorites from local storage if not in config
    if (!this._config.favorites) {
      this._config.favorites = JSON.parse(localStorage.getItem('control4_favorites') || '[]');
    }
    
    this._prevPlayingStates = {};
    this._optimisticSources = {};
    this._optimisticMutes = {};
    this._optimisticVolumes = {};
  }

  static getConfigElement() {
    return document.createElement("control4-card-editor");
  }

  set hass(hass) {
    this._hass = hass;
    
    // Fetch entity & device registries to find entities by platform and parent device name
    if (!this._entityReg && !this._fetchingReg && hass && typeof hass.callWS === 'function') {
      this._fetchingReg = true;
      Promise.allSettled([
        hass.callWS({ type: "config/entity_registry/list" }),
        hass.callWS({ type: "config/device_registry/list" }),
      ]).then(([entRes, devRes]) => {
        if (entRes.status === 'fulfilled') {
          this._entityReg = entRes.value;
        } else {
          console.error("Failed to get entity registry", entRes.reason);
          this._entityReg = [];
        }
        this._deviceReg = devRes.status === 'fulfilled' ? devRes.value : [];
        this._fetchingReg = false;
        this.render(true);
      });
    }
    
    // Clear optimistic states that match the actual state
    if (hass) {
      for (const id in this._optimisticSources) {
        if (hass.states[id]?.attributes?.source === this._optimisticSources[id]) {
          delete this._optimisticSources[id];
        }
      }
      for (const id in this._optimisticMutes) {
        if (hass.states[id]?.attributes?.is_volume_muted === this._optimisticMutes[id]) {
          delete this._optimisticMutes[id];
        }
      }
      for (const id in this._optimisticVolumes) {
        const actualVol = Math.round((hass.states[id]?.attributes?.volume_level || 0) * 100);
        if (actualVol === this._optimisticVolumes[id]) {
          delete this._optimisticVolumes[id];
        }
      }
    }
    
    // Auto-detect playing source and switch zone/input
    // this.autoDetectPlaying();
    
    this.render();
  }

  autoDetectPlaying() {
    if (!this._hass || !this._config.mappings) return;
    
    // Don't auto-switch if the user is actively interacting with the card
    if (this._userInteracting) return;
    
    const mappings = this._config.mappings;
    
    for (const [inputName, playerId] of Object.entries(mappings)) {
      const playerState = this._hass.states[playerId];
      const isPlaying = playerState && (playerState.state === 'playing' || playerState.state === 'on');
      const wasPlaying = this._prevPlayingStates[playerId] || false;
      
      // Update state for next check
      this._prevPlayingStates[playerId] = isPlaying;
      
      // Only auto-switch if it JUST started playing (edge detection)
      // or if it's the first run and something is playing.
      const isNewPlay = isPlaying && !wasPlaying;
      const isFirstRun = this._isFirstAutoDetect === undefined;
      
      if (isNewPlay || (isFirstRun && isPlaying)) {
        // Find which zone has this input selected
        const selectedZoneSourceList = this._hass.states[this.selectedZoneId]?.attributes?.source_list || [];
        const zones = Object.keys(this._hass.states).filter(id => {
          if (!id.startsWith('media_player.')) return false;
          const state = this._hass.states[id];
          return state && JSON.stringify(state.attributes.source_list || []) === JSON.stringify(selectedZoneSourceList);
        });
        
        for (const zoneId of zones) {
          const zoneState = this._hass.states[zoneId];
          if (zoneState && zoneState.attributes.source === inputName) {
            if (this.selectedZoneId !== zoneId || this.selectedInputName !== inputName) {
              this.selectedZoneId = zoneId;
              this.selectedInputName = inputName;
              this.render(true);
            }
            return;
          }
        }
      }
    }
  }

  getChannel(zoneId) {
    if (!this._entityReg) return null;
    const entry = this._entityReg.find(e => e.entity_id === zoneId);
    if (entry && entry.unique_id) {
      const match = entry.unique_id.match(/_ch(\d+)$/);
      return match ? match[1] : null;
    }
    return null;
  }

  findEntityByUniqueId(pattern) {
    if (!this._entityReg) return null;
    const entry = this._entityReg.find(e => e.unique_id && e.unique_id.includes(pattern));
    return entry ? entry.entity_id : null;
  }

  // Entities of the selected zone shown in the EQ & Audio Settings panel.
  getZoneEqControls() {
    const channel = this.getChannel(this.selectedZoneId);
    if (!channel || !this._entityReg || !this._hass) return null;
    const zoneEntry = this._entityReg.find(e => e.entity_id === this.selectedZoneId);
    const zoneUid = zoneEntry?.unique_id || null;
    const find = (suffix) => {
      const entry = zoneUid
        ? this._entityReg.find(e => e.unique_id === `${zoneUid}_${suffix}`)
        : this._entityReg.find(e => e.unique_id && e.unique_id.endsWith(`_ch${channel}_${suffix}`));
      return entry && this._hass.states[entry.entity_id] ? entry.entity_id : null;
    };
    const sliders = [
      ['bass', 'Bass', false], ['treble', 'Treble', false], ['balance', 'Balance', false],
      ['peq_band_1_gain', '80 Hz', true], ['peq_band_2_gain', '125 Hz', true], ['peq_band_3_gain', '250 Hz', true],
      ['peq_band_4_gain', '1 kHz', true], ['peq_band_5_gain', '4 kHz', true],
    ].map(([suffix, label, isPeq]) => ({ id: find(suffix), label, isPeq })).filter(c => c.id);
    const selects = [
      ['dsp_preset', 'DSP Preset'],
      ['output_mode', 'Output Mode'],
      ['bass_shelf_freq', 'Bass Shelf Frequency'],
      ['treble_shelf_freq', 'Treble Shelf Frequency'],
    ].map(([suffix, label]) => ({ id: find(suffix), label })).filter(c => c.id);
    const reset = find('reset_eq');
    const chassisUid = zoneUid ? zoneUid.replace(/_ch\d+$/, '') : null;
    const findChassis = (suffix) => {
      if (!chassisUid) return null;
      const entry = this._entityReg.find(e => e.unique_id === `${chassisUid}_${suffix}`);
      return entry && this._hass.states[entry.entity_id] ? entry.entity_id : null;
    };
    const powerSave = findChassis('power_save');
    const inputGains = [];
    const zoneSources = this._hass.states[this.selectedZoneId]?.attributes?.source_list || [];
    for (let idx = 1; idx <= 16; idx += 1) {
      const id = findChassis(`input_gain_${idx}`);
      if (id) {
        const srcLabel = zoneSources[idx - 1] || `Input ${idx}`;
        inputGains.push({ id, label: srcLabel });
      }
    }
    if (!sliders.length && !selects.length && !reset && !powerSave && !inputGains.length) return null;
    return { sliders, selects, reset, powerSave, inputGains };
  }

  escapeHtml(value) {
    return escapeHtmlText(value);
  }

  buildEqCurveSvg(values) {
    const w = 500;
    const h = 80;
    const padY = 14;
    const n = values.length;
    if (!n) return '';
    const pts = values.map((raw, i) => {
      const v = Number.isFinite(Number(raw)) ? Math.max(-12, Math.min(12, Number(raw))) : 0;
      const xPct = ((i + 0.5) / n) * 100;
      const x = (xPct / 100) * w;
      const y = padY + ((12 - v) / 24) * (h - padY * 2);
      const yPct = (y / h) * 100;
      return { x, y, xPct, yPct };
    });
    let lineD = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i += 1) {
      const p0 = pts[i];
      const p1 = pts[i + 1];
      const cx = ((p0.x + p1.x) / 2).toFixed(1);
      lineD += ` C ${cx} ${p0.y.toFixed(1)}, ${cx} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
    }
    const areaD = `${lineD} L ${pts[pts.length - 1].x.toFixed(1)} ${h} L ${pts[0].x.toFixed(1)} ${h} Z`;
    const midY = (h / 2).toFixed(1);
    const dots = pts.map(p => `<span class="geq-dot" style="left: ${p.xPct.toFixed(2)}%; top: ${p.yPct.toFixed(2)}%;"></span>`).join('');
    return `
      <svg class="geq-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
        <defs>
          <linearGradient id="geqFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#03a9f4" stop-opacity="0.38" />
            <stop offset="100%" stop-color="#03a9f4" stop-opacity="0.02" />
          </linearGradient>
        </defs>
        <line x1="0" y1="${midY}" x2="${w}" y2="${midY}" stroke="rgba(255,255,255,0.18)" stroke-dasharray="5 5" stroke-width="1" vector-effect="non-scaling-stroke" />
        <path d="${areaD}" fill="url(#geqFill)" />
        <path d="${lineD}" fill="none" stroke="#03a9f4" stroke-width="2.5" stroke-linecap="round" vector-effect="non-scaling-stroke" />
      </svg>${dots}`;
  }

  updateEqCurveSvg() {
    const svgWrap = this.querySelector('#eq-panel .geq-curve-wrap');
    if (!svgWrap) return;
    const vals = Array.from(this.querySelectorAll('#eq-panel .geq-slider')).map(el => Number(el.value));
    if (vals.length) {
      svgWrap.innerHTML = this.buildEqCurveSvg(vals);
    }
  }

  renderEqPanel() {
    const card = this.querySelector('ha-card');
    if (!card) return;
    const existing = this.querySelector('#eq-panel');
    if (existing) existing.remove();
    if (!this._eqOpen) return;
    const controls = this.getZoneEqControls();
    if (!controls) { this._eqOpen = false; return; }
    const zoneName = this._hass.states[this.selectedZoneId]?.attributes?.friendly_name || '';
    const peqSliders = controls.sliders.filter(c => c.isPeq);
    const toneSliders = controls.sliders.filter(c => !c.isPeq);
    const geqHtml = peqSliders.length ? (() => {
      const vals = peqSliders.map(c => {
        const val = Number(this._hass.states[c.id]?.state);
        return Number.isFinite(val) ? val : 0;
      });
      const cols = peqSliders.map((c, idx) => {
        const st = this._hass.states[c.id];
        const num = vals[idx];
        const min = Number(st.attributes.min); const max = Number(st.attributes.max); const step = Number(st.attributes.step);
        return `
          <div class="geq-col">
            <span class="geq-val">${num > 0 ? '+' : ''}${num}</span>
            <div class="geq-slider-wrap">
              <input class="geq-slider eq-ctl-number" type="range" data-entity="${this.escapeHtml(c.id)}"
                min="${Number.isFinite(min) ? min : -12}" max="${Number.isFinite(max) ? max : 12}" step="${Number.isFinite(step) && step > 0 ? step : 1}" value="${num}">
            </div>
            <span class="geq-freq">${this.escapeHtml(c.label)}</span>
          </div>`;
      }).join('');
      return `
        <div class="geq-box">
          <div class="geq-curve-wrap">${this.buildEqCurveSvg(vals)}</div>
          <div class="geq-cols">${cols}</div>
        </div>`;
    })() : '';
    const sliderHtml = toneSliders.length ? `
      <div class="eq-section">
        ${toneSliders.map(c => {
          const st = this._hass.states[c.id];
          const val = Number(st.state);
          const num = Number.isFinite(val) ? val : 0;
          const min = Number(st.attributes.min); const max = Number(st.attributes.max); const step = Number(st.attributes.step);
          return `
            <div class="eq-row">
              <span class="eq-label">${this.escapeHtml(c.label)}</span>
              <input class="vol-slider eq-ctl-number" type="range" data-entity="${this.escapeHtml(c.id)}"
                min="${Number.isFinite(min) ? min : -12}" max="${Number.isFinite(max) ? max : 12}" step="${Number.isFinite(step) && step > 0 ? step : 1}" value="${num}">
              <span class="eq-value">${num > 0 ? '+' : ''}${num}</span>
            </div>`;
        }).join('')}
      </div>` : '';
    const selectHtml = controls.selects.length ? `
      <div class="eq-select-grid">
        ${controls.selects.map(c => {
          const st = this._hass.states[c.id];
          const options = (st.attributes.options || []).map(o =>
            `<option value="${this.escapeHtml(o)}" ${o === st.state ? 'selected' : ''}>${this.escapeHtml(o)}</option>`).join('');
          return `
            <div class="eq-select-item">
              <label class="glass-label" style="margin-bottom: 4px; font-size: 10px;">${this.escapeHtml(c.label)}</label>
              <select class="glass-select eq-ctl-select" style="padding: 6px 8px; font-size: 12px;" data-entity="${this.escapeHtml(c.id)}">${options}</select>
            </div>`;
        }).join('')}
      </div>` : '';
    const powerSaveHtml = controls.powerSave ? (() => {
      const st = this._hass.states[controls.powerSave];
      const isOn = st?.state === 'on';
      return `
        <div class="eq-section eq-toggle-row">
          <span class="eq-label" style="font-size: 12px; font-weight: 500; color: var(--text-color);">Power Save / Standby</span>
          <label class="eq-switch">
            <input type="checkbox" class="eq-ctl-switch" data-entity="${this.escapeHtml(controls.powerSave)}" ${isOn ? 'checked' : ''}>
            <span class="eq-switch-track"></span>
          </label>
        </div>`;
    })() : '';
    const inputGainHtml = controls.inputGains?.length ? `
      <details class="eq-section eq-details">
        <summary class="eq-details-summary">Input Gain (${controls.inputGains.length})</summary>
        <div class="eq-gain-grid">
          ${controls.inputGains.map(c => {
            const st = this._hass.states[c.id];
            const val = Number(st.state);
            const num = Number.isFinite(val) ? val : 0;
            const min = Number(st.attributes.min); const max = Number(st.attributes.max); const step = Number(st.attributes.step);
            return `
              <div class="eq-row" style="margin-bottom: 6px;">
                <span class="eq-label" style="white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" title="${this.escapeHtml(c.label)}">${this.escapeHtml(c.label)}</span>
                <input class="vol-slider eq-ctl-number" type="range" data-entity="${this.escapeHtml(c.id)}"
                  min="${Number.isFinite(min) ? min : -12}" max="${Number.isFinite(max) ? max : 12}" step="${Number.isFinite(step) && step > 0 ? step : 1}" value="${num}">
                <span class="eq-value">${num > 0 ? '+' : ''}${num}</span>
              </div>`;
          }).join('')}
        </div>
      </details>` : '';
    const panel = document.createElement('div');
    panel.id = 'eq-panel';
    panel.className = 'eq-panel';
    panel.innerHTML = `
      <div class="eq-panel-header">
        <div style="font-weight: bold; font-size: 15px;">EQ &amp; Audio Settings<span style="display:block; font-size: 11px; font-weight: normal; color: var(--text-color-secondary);">${this.escapeHtml(zoneName)}</span></div>
        <button id="eq-close" class="power-btn" title="Close"><ha-icon icon="mdi:close"></ha-icon></button>
      </div>
      ${powerSaveHtml}
      ${selectHtml}
      ${geqHtml}
      ${sliderHtml}
      ${inputGainHtml}
      ${controls.reset ? `<button class="eq-reset" data-entity="${this.escapeHtml(controls.reset)}">Reset EQ to Defaults</button>` : ''}
    `;
    card.appendChild(panel);
  }

  isZoneOn(zoneState) {
    return ['on', 'playing', 'paused', 'buffering', 'idle'].includes(zoneState?.state);
  }

  getMappedPlayerId(inputName = this.selectedInputName) {
    const explicit = this._config?.mappings?.[inputName];
    if (explicit) return explicit;
    const zoneState = this._hass?.states?.[this.selectedZoneId];
    const linkedMap = zoneState?.attributes?.linked_inputs;
    if (linkedMap && typeof linkedMap === 'object' && inputName && linkedMap[inputName]) {
      return linkedMap[inputName];
    }
    const linked = zoneState?.attributes?.linked_input_entity_id;
    if (linked) {
      const currentSource = this._optimisticSources?.[this.selectedZoneId] || zoneState?.attributes?.source;
      if (!inputName || currentSource === inputName) {
        return linked;
      }
    }
    return null;
  }

  render(force = false) {
    try {
      if (!this._hass) return;
      
      // Avoid blowing away innerHTML if the card is already rendered,
      // which causes dropdowns to close while the user is interacting.
      if (!force && this.querySelector('#zone-select')) {
        this.updateVolatileStates();
        return;
      }
      
      // 1. Find zones
      let zones = [];
      if (this._entityReg) {
        const deviceFilter = this._config?.device_id || '';
        const integrationEntities = this._entityReg.filter(
          e => e.platform === 'control4_mediaplayer' && (!deviceFilter || e.device_id === deviceFilter)
        );
        
        zones = integrationEntities
          .filter(e => e.entity_id.startsWith('media_player.'))
          .map(e => e.entity_id)
          .filter(id => id in this._hass.states); // Ensure entity exists in current states
      }
      
      // Fallback
      if (zones.length === 0 && !this._entityReg) {
        const refZone = this._config?.default_zone || Object.keys(this._hass.states).find(id => id.startsWith('media_player.') && this._hass.states[id].attributes.source_list);
        const refSourceList = refZone ? this._hass.states[refZone].attributes.source_list : [];
        zones = Object.keys(this._hass.states).filter(id => {
          if (!id.startsWith('media_player.')) return false;
          const state = this._hass.states[id];
          return state && JSON.stringify(state.attributes.source_list || []) === JSON.stringify(refSourceList);
        });
      }
      
      if (zones.length === 0) {
        this.innerHTML = `
          <ha-card style="padding: 16px;">
            <div style="color: var(--secondary-text-color);">No Control4 zones found.</div>
          </ha-card>
        `;
        return;
      }
      
      // Look up parent device names for a zone so we only strip an actual
      // device label prefix (never shared room words like "Master ").
      const getDeviceNames = (deviceId) => {
        if (!deviceId) return [];
        const dev =
          (Array.isArray(this._deviceReg) && this._deviceReg.find(d => d.id === deviceId)) ||
          this._hass?.devices?.[deviceId];
        if (!dev) return [];
        return [dev.name_by_user, dev.name]
          .filter(v => typeof v === 'string' && v.trim().length > 0)
          .map(v => v.trim());
      };

      const getShortName = (name, zoneId = null) => {
        if (!name) return "";
        let cleaned = name;
        let strippedDevice = false;
        if (zoneId && this._entityReg) {
          const regEntry = this._entityReg.find(e => e.entity_id === zoneId);
          // If the user hasn't set a custom override in HA's entity registry,
          // original_name is the clean zone_custom_name without the device prefix
          if (regEntry && !regEntry.name && regEntry.original_name) {
            return regEntry.original_name.replace(/^\d+\s+/, '');
          }
          if (regEntry && regEntry.device_id) {
            for (const devName of getDeviceNames(regEntry.device_id)) {
              const prefix = `${devName} `;
              if (
                cleaned.length > prefix.length &&
                cleaned.toLowerCase().startsWith(prefix.toLowerCase())
              ) {
                cleaned = cleaned.substring(prefix.length);
                strippedDevice = true;
                break;
              }
            }
          }
        }
        if (!strippedDevice) {
          cleaned = cleaned.replace(/^(Matrix Amp|Audio Matrix Switch|Episode Amp)\s+/i, '');
        }
        return cleaned.replace(/^\d+\s+/, '');
      };

      // Ensure selected zone is valid
      if (!this.selectedZoneId || !zones.includes(this.selectedZoneId)) {
        this.selectedZoneId = this._config?.default_zone || zones[0];
      }
      
      const selectedZoneState = this._hass.states[this.selectedZoneId];
      const inputs = selectedZoneState?.attributes?.source_list || [];
      
      if (!this.selectedInputName || !inputs.includes(this.selectedInputName)) {
        this.selectedInputName = selectedZoneState?.attributes?.source || (inputs.length > 0 ? inputs[0] : '');
      }
      
      // Helper to get volume (including optimistic)
      const getZoneVol = (id) => {
        const raw = this._optimisticVolumes[id] !== undefined
          ? Number(this._optimisticVolumes[id])
          : Math.round((Number(this._hass.states[id]?.attributes?.volume_level) || 0) * 100);
        return Number.isFinite(raw) ? Math.max(0, Math.min(100, raw)) : 0;
      };
      
      const vol = getZoneVol(this.selectedZoneId);
      
      // Helper to get mute state (including optimistic)
      const getZoneMute = (id) => this._optimisticMutes[id] !== undefined ? Boolean(this._optimisticMutes[id]) : Boolean(this._hass.states[id]?.attributes?.is_volume_muted);
      
      const isMuted = getZoneMute(this.selectedZoneId);
      const isUnavailable = selectedZoneState?.state === 'unavailable';
      const isOn = this.isZoneOn(selectedZoneState);
      
      // Get mapped player for media info (config mapping or integration linked_input_entity_id)
      const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);
      this._renderedMappedPlayerId = mappedPlayerId;
      this._renderedUnavailable = isUnavailable;
      const mappedPlayerState = mappedPlayerId ? this._hass.states[mappedPlayerId] : null;
      const artwork = sanitizeArtworkUrl(mappedPlayerState?.attributes?.entity_picture);
      
      // Get favorites from local storage or config
      const favorites = this._config.favorites || [];
      
      // Helper to get source (including optimistic)
      const getZoneSource = (id) => this._optimisticSources[id] || this._hass.states[id]?.attributes?.source;
      
      // Find joined zones for volume controls
      const joinedZones = zones.filter(id => id !== this.selectedZoneId && getZoneSource(id) === this.selectedInputName);
      
      
      // 2. Render UI with dropdowns and Glassmorphism
      this.innerHTML = `
        <style>
          .glass-card {
            --text-color: var(--primary-text-color, white);
            --text-color-secondary: var(--secondary-text-color, rgba(255, 255, 255, 0.5));
            --text-color-disabled: var(--disabled-text-color, rgba(255, 255, 255, 0.3));
            --card-bg: var(--ha-card-background, var(--card-background-color, rgba(255, 255, 255, 0.05)));
            --border-color: var(--ha-card-border-color, rgba(255, 255, 255, 0.1));
            --glass-bg: rgba(var(--rgb-primary-text-color, 255, 255, 255), 0.05);
            --glass-bg-hover: rgba(var(--rgb-primary-text-color, 255, 255, 255), 0.1);
            --glass-bg-active: rgba(var(--rgb-primary-text-color, 255, 255, 255), 0.15);
            --select-arrow: url("data:image/svg+xml;utf8,<svg fill='gray' height='24' viewBox='0 0 24 24' width='24' xmlns='http://www.w3.org/2000/svg'><path d='M7 10l5 5 5-5z'/><path d='M0 0h24v24H0z' fill='none'/></svg>");
            
            position: relative;
            background: var(--card-bg) !important;
            backdrop-filter: blur(10px) !important;
            -webkit-backdrop-filter: blur(10px) !important;
            border: 1px solid var(--border-color) !important;
            border-radius: var(--ha-card-border-radius, 16px) !important;
            padding: 20px !important;
            color: var(--text-color) !important;
            box-shadow: var(--ha-card-box-shadow, 0 8px 32px 0 rgba(0, 0, 0, 0.37)) !important;
            overflow: hidden;
          }
          
          .glass-card.has-artwork {
            --text-color: white;
            --text-color-secondary: rgba(255, 255, 255, 0.6);
            --text-color-disabled: rgba(255, 255, 255, 0.3);
            --card-bg: rgba(0, 0, 0, 0.25);
            --border-color: rgba(255, 255, 255, 0.1);
            --glass-bg: rgba(255, 255, 255, 0.05);
            --glass-bg-hover: rgba(255, 255, 255, 0.15);
            --glass-bg-active: rgba(255, 255, 255, 0.2);
            --select-arrow: url("data:image/svg+xml;utf8,<svg fill='white' height='24' viewBox='0 0 24 24' width='24' xmlns='http://www.w3.org/2000/svg'><path d='M7 10l5 5 5-5z'/><path d='M0 0h24v24H0z' fill='none'/></svg>");
          }
          
          .card-bg {
            position: absolute;
            top: -20px; left: -20px; right: -20px; bottom: -20px;
            background-image: url('${artwork || ''}');
            background-size: cover;
            background-position: center;
            filter: blur(40px) brightness(0.4);
            z-index: 0;
            display: ${artwork ? 'block' : 'none'};
          }
          
          .card-content {
            position: relative;
            z-index: 1;
          }
          
          .card-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
            gap: 24px;
          }
          
          .glass-label {
            display: block;
            margin-bottom: 6px;
            font-size: 11px;
            text-transform: uppercase;
            letter-spacing: 1px;
            color: var(--text-color-secondary);
          }
          
          .glass-select {
            width: 100%;
            padding: 12px;
            background: var(--glass-bg) !important;
            color: var(--text-color) !important;
            border: 1px solid var(--border-color) !important;
            border-radius: 8px !important;
            font-size: 14px;
            backdrop-filter: blur(5px);
            -webkit-backdrop-filter: blur(5px);
            cursor: pointer;
            appearance: none;
            -webkit-appearance: none;
            background-image: var(--select-arrow);
            background-repeat: no-repeat;
            background-position-x: 98%;
            background-position-y: 50%;
            transition: border 0.3s;
          }
          
          .glass-select:focus {
            border: 1px solid var(--text-color-secondary) !important;
            outline: none;
          }
          
          .glass-select option {
            background: var(--card-background-color, #2c2c2c);
            color: var(--primary-text-color, white);
          }
          
          .glass-card.has-artwork .glass-select option {
            background: #2c2c2c;
            color: white;
          }
          
          .header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 20px;
          }
          
          .power-btn {
            background: none;
            border: none;
            color: ${isOn ? '#03a9f4' : 'var(--text-color-disabled)'};
            cursor: pointer;
            padding: 8px;
            border-radius: 50%;
            background: var(--glass-bg);
            display: flex;
            align-items: center;
            justify-content: center;
          }
          
          .vol-container {
            display: flex;
            flex-direction: column;
            align-items: stretch;
            background: var(--glass-bg);
            padding: 10px;
            border-radius: 8px;
            border: 1px solid var(--border-color);
            min-width: 0; /* Prevent grid overflow */
          }
          
          .vol-title {
            font-size: 12px;
            font-weight: bold;
            margin-bottom: 4px;
            color: var(--text-color);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
          }
          
          .vol-control-row {
            display: flex;
            align-items: center;
            gap: 8px;
            white-space: nowrap;
          }
          
          .vol-slider {
            flex: 1;
            margin: 0;
            accent-color: #03a9f4;
            min-width: 50px; /* Prevent slider from vanishing */
          }
          
          .vol-percentage {
            font-size: 13px;
            width: 35px;
            text-align: right;
            color: var(--text-color-secondary);
            flex-shrink: 0; /* Prevent percentage from shrinking */
          }
          
          .fav-chip {
            background: var(--glass-bg);
            padding: 6px 12px;
            border-radius: 16px;
            font-size: 12px;
            color: var(--text-color);
            cursor: pointer;
            display: flex;
            align-items: center;
            border: 1px solid var(--border-color);
            transition: all 0.3s ease;
          }
          
          .fav-chip:hover {
            background: var(--glass-bg-hover);
            transform: translateY(-1px);
          }
          
          .player-controls {
            display: flex;
            justify-content: center;
            gap: 20px;
            margin-top: 15px;
          }
          
          .control-btn {
            background: none;
            border: none;
            color: var(--text-color);
            cursor: pointer;
            padding: 10px;
            border-radius: 50%;
            background: var(--glass-bg);
            display: flex;
            align-items: center;
            justify-content: center;
            transition: all 0.2s;
            width: 40px;
            height: 40px;
          }
          
          .control-btn:hover {
            background: var(--glass-bg-hover);
            transform: scale(1.05);
          }
          
          .col-section {
            display: flex;
            flex-direction: column;
            gap: 16px;
          }
          
          .zone-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
            gap: 8px;
            background: var(--glass-bg);
            padding: 12px;
            border-radius: 8px;
            border: 1px solid var(--border-color);
          }
          
          .zone-grid.compact {
            grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
            gap: 6px;
            padding: 8px;
            max-height: 185px;
            overflow-y: auto;
          }

          .zone-grid.compact .zone-chip {
            padding: 6px 4px;
            font-size: 11px;
          }

          .zone-chip {
            background: var(--glass-bg);
            padding: 8px;
            border-radius: 6px;
            font-size: 12px;
            color: var(--text-color);
            cursor: pointer;
            text-align: center;
            border: 1px solid var(--border-color);
            transition: all 0.2s;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
          }
          
          .zone-chip.joined {
            background: rgba(3, 169, 244, 0.2);
            border: 1px solid rgba(3, 169, 244, 0.4);
            color: #03a9f4;
            font-weight: bold;
          }
          
          .zone-chip:hover {
            background: var(--glass-bg-hover);
          }
          
          .zone-chip.joined:hover {
            background: rgba(3, 169, 244, 0.3);
          }
          
          .vol-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
            gap: 8px;
            margin-top: 8px;
          }
          
          .glass-card { position: relative; }
          .eq-panel {
            position: absolute;
            inset: 0;
            z-index: 20;
            overflow-y: auto;
            padding: 20px;
            box-sizing: border-box;
            background-color: var(--card-background-color, #1c1c1c);
            background-image: linear-gradient(var(--card-background-color, #1c1c1c), var(--card-background-color, #1c1c1c));
            border-radius: inherit;
            color: var(--text-color);
          }
          .eq-panel-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
          .eq-row { display: grid; grid-template-columns: 90px 1fr 44px; align-items: center; gap: 10px; margin-bottom: 8px; font-size: 13px; }
          .eq-label { color: var(--text-color-secondary); }
          .eq-value { text-align: right; font-variant-numeric: tabular-nums; }
          .eq-reset {
            width: 100%; margin-top: 12px; padding: 10px; border-radius: 8px; cursor: pointer;
            background: var(--glass-bg); color: var(--text-color); border: 1px solid var(--border-color);
          }
          .eq-reset:hover { background: var(--glass-bg-hover); }
          .geq-box {
            background: var(--glass-bg);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 12px 10px 10px;
            margin: 10px 0 12px;
          }
          .geq-curve-wrap { position: relative; width: 100%; height: 80px; margin-bottom: 6px; }
          .geq-svg { width: 100%; height: 100%; display: block; overflow: visible; }
          .geq-dot {
            position: absolute;
            width: 10px;
            height: 10px;
            border-radius: 50%;
            background: #03a9f4;
            border: 2px solid #ffffff;
            transform: translate(-50%, -50%);
            pointer-events: none;
            box-shadow: 0 0 6px rgba(3, 169, 244, 0.7);
          }
          .geq-cols { display: grid; grid-template-columns: repeat(5, 1fr); gap: 4px; align-items: center; }
          .geq-col { display: flex; flex-direction: column; align-items: center; gap: 6px; }
          .geq-val { font-size: 11px; font-weight: 600; color: #03a9f4; font-variant-numeric: tabular-nums; }
          .geq-slider-wrap { height: 96px; display: flex; align-items: center; justify-content: center; }
          .geq-slider {
            width: 88px;
            height: 6px;
            transform: rotate(-90deg);
            accent-color: #03a9f4;
            cursor: pointer;
            margin: 0;
          }
          .geq-freq { font-size: 11px; color: var(--text-color-secondary); white-space: nowrap; }
          .eq-select-grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 8px;
            margin-bottom: 10px;
          }
          .eq-section {
            background: var(--glass-bg);
            border: 1px solid var(--border-color);
            border-radius: 10px;
            padding: 10px 12px;
            margin-bottom: 10px;
          }
          .eq-section .eq-row:last-child { margin-bottom: 0; }
          .eq-toggle-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 8px 12px;
          }
          .eq-switch { position: relative; display: inline-block; width: 38px; height: 22px; cursor: pointer; }
          .eq-switch input { opacity: 0; width: 0; height: 0; }
          .eq-switch-track {
            position: absolute; inset: 0; border-radius: 999px;
            background: rgba(255,255,255,0.18); transition: background 0.2s;
          }
          .eq-switch-track::before {
            content: ""; position: absolute; width: 16px; height: 16px; left: 3px; top: 3px;
            border-radius: 50%; background: #fff; transition: transform 0.2s;
          }
          .eq-switch input:checked + .eq-switch-track { background: #03a9f4; }
          .eq-switch input:checked + .eq-switch-track::before { transform: translateX(16px); }
          .eq-details-summary {
            cursor: pointer; font-size: 11px; font-weight: 600; text-transform: uppercase;
            letter-spacing: 0.6px; color: var(--text-color-secondary); user-select: none;
          }
          .eq-gain-grid { margin-top: 10px; }

          .manual-fav-form {
            display: flex;
            flex-direction: column;
            gap: 8px;
            background: var(--glass-bg);
            padding: 12px;
            border-radius: 8px;
            border: 1px solid var(--border-color);
            margin-bottom: 12px;
          }
          
          .manual-fav-form input, .manual-fav-form select {
            width: 100%;
            padding: 8px;
            background: var(--glass-bg) !important;
            color: var(--text-color) !important;
            border: 1px solid var(--border-color) !important;
            border-radius: 4px !important;
            font-size: 13px;
            box-sizing: border-box !important;
          }
          
          .manual-fav-form button {
            width: 100%;
            padding: 10px;
            background: #03a9f4;
            color: white;
            border: none;
            border-radius: 6px;
            cursor: pointer;
            font-weight: bold;
            font-size: 13px;
            transition: background 0.2s;
            box-sizing: border-box !important;
          }
          
          .manual-fav-form select option {
            background: var(--card-background-color, #2c2c2c) !important;
            color: var(--primary-text-color, white) !important;
          }
          
          .glass-card.has-artwork .manual-fav-form select option {
            background: #2c2c2c !important;
            color: white !important;
          }
          

        </style>

        <ha-card class="glass-card ${artwork ? 'has-artwork' : ''}">
          <div class="card-bg"></div>
          
          <div class="card-content">
            <div class="header">
              <div style="display: flex; align-items: center; gap: 10px;">
                <div style="font-size: 18px; font-weight: bold; letter-spacing: 1px;">${this.escapeHtml(this._config.title || 'Control4 Command Center')}</div>
                ${isUnavailable ? `<span style="font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px; background: rgba(244, 67, 54, 0.2); color: #ef5350; border: 1px solid rgba(244, 67, 54, 0.4);">Offline</span>` : ''}
              </div>
              <div style="display: flex; align-items: center; gap: 8px;">
                ${!isUnavailable && this.selectedInputName ? `<button id="party-btn" class="power-btn" title="Party Mode (Sync All Zones)"><ha-icon icon="mdi:party-popper"></ha-icon></button>` : ''}
                ${this.getZoneEqControls() && !isUnavailable ? `<button id="eq-btn" class="power-btn" title="EQ &amp; Audio Settings"><ha-icon icon="mdi:tune-vertical"></ha-icon></button>` : ''}
                <button id="power-btn" class="power-btn" title="${isUnavailable ? 'Zone Unavailable' : 'Toggle Power'}" ${isUnavailable ? 'disabled style="opacity: 0.4; cursor: not-allowed;"' : ''}>
                  <ha-icon icon="mdi:power"></ha-icon>
                </button>
              </div>
            </div>
            
            <div class="card-grid">
              <!-- Left Column: Now Playing & Controls -->
              <div class="col-section">
                <!-- Media Info -->
                <div id="media-info-container">
                  ${mappedPlayerState ? `
                    <div style="background: var(--glass-bg); padding: 16px; border-radius: 12px; position: relative; border: 1px solid var(--border-color);">
                      <div style="display: flex; align-items: center;">
                        <div class="media-artwork" style="margin-right: 16px;">
                          ${artwork ? `
                            <img src="${this.escapeHtml(artwork)}" style="width: 70px; height: 70px; border-radius: 8px; object-fit: cover; box-shadow: 0 4px 10px rgba(0,0,0,0.3);">
                          ` : `
                            <div style="width: 70px; height: 70px; border-radius: 8px; background: var(--glass-bg); display: flex; align-items: center; justify-content: center;">
                              <ha-icon icon="mdi:music" style="color: var(--text-color-disabled); font-size: 30px;"></ha-icon>
                            </div>
                          `}
                        </div>
                        <div style="flex: 1; min-width: 0; padding-right: 70px;">
                          <div class="media-title" style="font-weight: bold; font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-bottom: 4px;">${this.escapeHtml(mappedPlayerState.attributes.media_title || 'Unknown Title')}</div>
                          <div class="media-artist" style="font-size: 13px; color: var(--text-color-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-bottom: 2px;">${this.escapeHtml(mappedPlayerState.attributes.media_artist || 'Unknown Artist')}</div>
                          <div style="font-size: 11px; color: var(--text-color-disabled);">via ${this.escapeHtml(mappedPlayerState.attributes.friendly_name || mappedPlayerId)}</div>
                        </div>
                        <div style="position: absolute; right: 12px; top: 12px; display: flex; gap: 8px;">

                          <button id="browse-btn" style="background: none; border: none; color: var(--text-color-secondary); cursor: pointer; padding: 2px;" title="Browse Media">
                            <ha-icon icon="mdi:folder-music"></ha-icon>
                          </button>
                          <button id="fav-btn" style="background: none; border: none; color: var(--text-color-secondary); cursor: pointer; padding: 2px;" title="Save as Favorite">
                            <ha-icon icon="mdi:star-outline"></ha-icon>
                          </button>
                        </div>
                      </div>
                      
                      <!-- Source Player Controls -->
                      <div class="player-controls">
                        <button class="control-btn" id="prev-btn" title="Previous"><ha-icon icon="mdi:skip-previous"></ha-icon></button>
                        <button class="control-btn" id="play-btn" style="width: 46px; height: 46px; background: var(--glass-bg-active);" title="Play/Pause"><ha-icon icon="${mappedPlayerState.state === 'playing' ? 'mdi:pause' : 'mdi:play'}"></ha-icon></button>
                        <button class="control-btn" id="next-btn" title="Next"><ha-icon icon="mdi:skip-next"></ha-icon></button>
                      </div>
                    </div>
                  ` : `
                    <div style="text-align: center; color: var(--text-color-disabled); font-size: 13px; padding: 20px; background: var(--glass-bg); border-radius: 12px; border: 1px solid var(--border-color); position: relative;">
                      No player mapped for this input.
                      <div style="position: absolute; right: 12px; top: 12px;">

                      </div>
                    </div>
                  `}
                </div>
                
                <!-- Volume -->
                <div>
                  <label class="glass-label">Volume</label>
                  
                  <div class="vol-grid">
                    <!-- Main Zone Volume -->
                    <div class="vol-container">
                      <div class="vol-title">
                        ${this.escapeHtml(getShortName(this._hass.states[this.selectedZoneId]?.attributes?.friendly_name || 'Main Zone', this.selectedZoneId))}
                      </div>
                      <div class="vol-control-row">
                        <button id="mute-btn" style="background:none; border:none; color: var(--text-color); cursor:pointer; padding:2px; display:flex; align-items:center;">
                          <ha-icon icon="${isMuted ? 'mdi:volume-off' : 'mdi:volume-high'}" style="font-size: 20px;"></ha-icon>
                        </button>
                        <input id="volume-slider" class="vol-slider" type="range" min="0" max="100" value="${vol}">
                        <span id="vol-text" class="vol-percentage">${vol}%</span>
                      </div>
                    </div>
                    
                    <!-- Linked Zones Volume -->
                    ${joinedZones.map(id => {
                      const zoneState = this._hass.states[id];
                      const zVol = getZoneVol(id);
                      const zMuted = getZoneMute(id);
                      const name = zoneState?.attributes?.friendly_name || id;
                      const shortName = getShortName(name, id);
                      const safeId = this.escapeHtml(id);
                      
                      return `
                        <div class="vol-container">
                          <div class="vol-title">${this.escapeHtml(shortName)}</div>
                          <div class="vol-control-row">
                            <button class="linked-mute-btn" data-zone="${safeId}" style="background:none; border:none; color: var(--text-color); cursor:pointer; padding:2px; display:flex; align-items:center;">
                              <ha-icon icon="${zMuted ? 'mdi:volume-off' : 'mdi:volume-high'}" style="font-size: 20px;"></ha-icon>
                            </button>
                            <input class="linked-vol-slider" data-zone="${safeId}" type="range" min="0" max="100" value="${zVol}" style="flex: 1; margin: 0; accent-color: #03a9f4; min-width: 50px;">
                            <span class="vol-percentage">${zVol}%</span>
                          </div>
                        </div>
                      `;
                    }).join('')}
                  </div>
                </div>
              </div>
              
              <!-- Right Column: Selection & Favorites -->
              <div class="col-section">
                <!-- Zone & Input Selection -->
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                  <div>
                    <label class="glass-label">Zone</label>
                    <select id="zone-select" class="glass-select">
                      ${zones.map(id => `<option value="${this.escapeHtml(id)}" ${id === this.selectedZoneId ? 'selected' : ''}>${this.escapeHtml(getShortName(this._hass.states[id].attributes.friendly_name || id, id))}</option>`).join('')}
                    </select>
                  </div>
                  <div>
                    <label class="glass-label">Input</label>
                    <select id="input-select" class="glass-select">
                      ${inputs.map(input => `<option value="${this.escapeHtml(input)}" ${input === this.selectedInputName ? 'selected' : ''}>${this.escapeHtml(input)}</option>`).join('')}
                    </select>
                  </div>
                </div>
                
                <!-- Zone Joining (Add/Remove Zones) -->
                <div>
                  <label class="glass-label">Linked Zones (Join)</label>
                  <div class="zone-grid ${zones.length > 8 ? 'compact' : ''}">
                    ${zones.filter(id => id !== this.selectedZoneId).map(id => {
                      const isJoined = getZoneSource(id) === this.selectedInputName;
                      const zoneState = this._hass.states[id];
                      const name = zoneState?.attributes?.friendly_name || id;
                      const shortName = getShortName(name, id);
                      return `
                        <div class="zone-chip ${isJoined ? 'joined' : ''}" data-zone="${this.escapeHtml(id)}">
                          ${this.escapeHtml(shortName)}
                        </div>
                      `;
                    }).join('')}
                    ${zones.length <= 1 ? `<div style="font-size: 11px; color: var(--text-color-disabled); grid-column: 1 / -1; text-align: center;">No other zones available.</div>` : ''}
                  </div>
                </div>
                
                <!-- Favorites Section -->
                <div>
                  <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                    <label class="glass-label" style="margin-bottom: 0;">Favorites</label>
                    <button id="toggle-manual-fav" style="background: none; border: none; color: var(--text-color-secondary); cursor: pointer; display: flex; align-items: center;" title="Add Manual Favorite">
                      <ha-icon icon="mdi:plus" style="font-size: 20px;"></ha-icon>
                    </button>
                  </div>
                  
                  <!-- Manual Favorite Form (Hidden by default) -->
                  <div id="manual-fav-form" class="manual-fav-form" style="display: none;">
                    <input id="manual-fav-name" placeholder="Favorite Name (e.g. NPR)">
                    <select id="manual-fav-input" title="Select Input/Player">
                      ${inputs.map(input => `<option value="${this.escapeHtml(input)}" ${input === this.selectedInputName ? 'selected' : ''}>Target: ${this.escapeHtml(input)}</option>`).join('')}
                    </select>
                    <input id="manual-fav-cmd" placeholder="Command (e.g. play NPR)">
                    <button id="save-manual-fav">Save Favorite</button>
                  </div>
                  
                  <div id="fav-chips-container" style="display: flex; flex-wrap: wrap; gap: 6px;">
                    ${favorites.map((fav, index) => `
                      <div class="fav-chip" data-index="${Number(index)}">
                        <span>${this.escapeHtml(fav.name)}</span>
                        <ha-icon icon="mdi:close" style="font-size: 14px; margin-left: 6px; opacity: 0.4;" data-action="delete" data-index="${Number(index)}"></ha-icon>
                      </div>
                    `).join('')}
                    ${(favorites.length === 0) ? `
                      <div style="font-size: 12px; color: var(--text-color-disabled); padding: 10px; text-align: center; background: var(--glass-bg); border-radius: 8px; width: 100%;">No favorites saved yet.</div>
                    ` : ''}
                  </div>
                </div>
              </div>
            </div> <!-- End Grid -->
            
          </div>
        </ha-card>
      `;
      
      // 3. Bind events
      this.setupEvents();
      this.renderEqPanel();
      
    } catch (e) {
      this.innerHTML = `
        <ha-card style="padding: 16px; color: red;">
          <h3>Render Error</h3>
          <pre>${this.escapeHtml(e.message)}</pre>
        </ha-card>
      `;
    }
  }
  
  setupEvents() {
    if (this._eventsSetup) return;
    this._eventsSetup = true;
    
    this.addEventListener('change', (ev) => {
      if (ev.target.id === 'zone-select') {
        this.selectedZoneId = ev.target.value;
        const newState = this._hass.states[this.selectedZoneId];
        // Automatically switch Input dropdown to the input it is currently on
        this.selectedInputName = newState?.attributes?.source || '';
        this.render(true); // Force re-render to update inputs
      } else if (ev.target.id === 'input-select') {
        this.selectedInputName = ev.target.value;
        
        // Mark as user interacting to prevent auto-detect from fighting back
        this._userInteracting = true;
        if (this._interactTimeout) clearTimeout(this._interactTimeout);
        this._interactTimeout = setTimeout(() => { this._userInteracting = false; }, 10000); // 10 sec buffer
        
        // Immediately set source on amp
        this._hass.callService('media_player', 'select_source', {
          entity_id: this.selectedZoneId,
          source: this.selectedInputName
        });
        
        this.render(true); // Force re-render to update media info
      } else if (ev.target.id === 'volume-slider') {
        const value = parseInt(ev.target.value);
        this._optimisticVolumes[this.selectedZoneId] = value;
        
        this._hass.callService('media_player', 'volume_set', {
          entity_id: this.selectedZoneId,
          volume_level: value / 100
        });
      } else if (ev.target.classList.contains('linked-vol-slider')) {
        const targetZoneId = ev.target.getAttribute('data-zone');
        const value = parseInt(ev.target.value);
        this._optimisticVolumes[targetZoneId] = value;
        
        this._hass.callService('media_player', 'volume_set', {
          entity_id: targetZoneId,
          volume_level: value / 100
        });
      } else if (ev.target.classList.contains('eq-ctl-number')) {
        this._hass.callService('number', 'set_value', {
          entity_id: ev.target.getAttribute('data-entity'),
          value: parseFloat(ev.target.value)
        });
      } else if (ev.target.classList.contains('eq-ctl-select')) {
        this._hass.callService('select', 'select_option', {
          entity_id: ev.target.getAttribute('data-entity'),
          option: ev.target.value
        });
      } else if (ev.target.classList.contains('eq-ctl-switch')) {
        this._hass.callService('switch', ev.target.checked ? 'turn_on' : 'turn_off', {
          entity_id: ev.target.getAttribute('data-entity')
        });
      }
    });
    
    this.addEventListener('input', (ev) => {
      if (ev.target.id === 'volume-slider') {
        const volText = this.querySelector('#vol-text');
        if (volText) volText.textContent = `${ev.target.value}%`;
      } else if (ev.target.classList.contains('linked-vol-slider')) {
        const span = ev.target.nextElementSibling;
        if (span) span.textContent = `${ev.target.value}%`;
      } else if (ev.target.classList.contains('eq-ctl-number')) {
        const val = Number(ev.target.value);
        if (ev.target.classList.contains('geq-slider')) {
          const col = ev.target.closest('.geq-col');
          const valEl = col ? col.querySelector('.geq-val') : null;
          if (valEl) valEl.textContent = `${val > 0 ? '+' : ''}${val}`;
          this.updateEqCurveSvg();
        } else {
          const span = ev.target.nextElementSibling;
          if (span) span.textContent = `${val > 0 ? '+' : ''}${val}`;
        }
      }
    });
    
    this.addEventListener('click', (ev) => {
      // Mark as user interacting
      this._userInteracting = true;
      if (this._interactTimeout) clearTimeout(this._interactTimeout);
      this._interactTimeout = setTimeout(() => { this._userInteracting = false; }, 10000);
      
      // Party Mode Button
      if (ev.target.closest('#party-btn')) {
        const zoneState = this._hass?.states?.[this.selectedZoneId];
        const rawVol = Number(zoneState?.attributes?.volume_level);
        const volPct = Number.isFinite(rawVol) ? Math.round(rawVol * 100) : 35;
        if (this.selectedInputName) {
          this._hass.callService('control4_mediaplayer', 'party_mode', {
            source: this.selectedInputName,
            volume: Math.max(0, Math.min(100, volPct))
          });
        }
        return;
      }

      // EQ & Audio Settings panel
      if (ev.target.closest('#eq-btn')) {
        this._eqOpen = !this._eqOpen;
        this.renderEqPanel();
        return;
      }
      if (ev.target.closest('#eq-close')) {
        this._eqOpen = false;
        this.renderEqPanel();
        return;
      }
      const eqReset = ev.target.closest('.eq-reset');
      if (eqReset) {
        this._hass.callService('button', 'press', { entity_id: eqReset.getAttribute('data-entity') });
        return;
      }

      // Power Button
      if (ev.target.closest('#power-btn')) {
        this._hass.callService('media_player', 'toggle', {
          entity_id: this.selectedZoneId
        });
      }
      
      // Mute Button
      if (ev.target.closest('#mute-btn')) {
        const selectedZoneState = this._hass.states[this.selectedZoneId];
        const isMuted = this._optimisticMutes[this.selectedZoneId] !== undefined ? this._optimisticMutes[this.selectedZoneId] : selectedZoneState?.attributes?.is_volume_muted || false;
        
        this._optimisticMutes[this.selectedZoneId] = !isMuted;
        
        // Optimistically toggle icon
        const icon = ev.target.closest('#mute-btn').querySelector('ha-icon');
        if (icon) {
          icon.setAttribute('icon', !isMuted ? 'mdi:volume-off' : 'mdi:volume-high');
        }
        
        this._hass.callService('media_player', 'volume_mute', {
          entity_id: this.selectedZoneId,
          is_volume_muted: !isMuted
        });
      }
      
      // Linked Mute Buttons
      const linkedMute = ev.target.closest('.linked-mute-btn');
      if (linkedMute) {
        const targetZoneId = linkedMute.getAttribute('data-zone');
        const zoneState = this._hass.states[targetZoneId];
        const isMuted = this._optimisticMutes[targetZoneId] !== undefined ? this._optimisticMutes[targetZoneId] : zoneState?.attributes?.is_volume_muted || false;
        
        this._optimisticMutes[targetZoneId] = !isMuted;
        
        // Optimistically toggle icon
        const icon = linkedMute.querySelector('ha-icon');
        if (icon) {
          icon.setAttribute('icon', !isMuted ? 'mdi:volume-off' : 'mdi:volume-high');
        }
        
        this._hass.callService('media_player', 'volume_mute', {
          entity_id: targetZoneId,
          is_volume_muted: !isMuted
        });
      }
      
      // Favorite Button
      if (ev.target.closest('#fav-btn')) {
        this.saveFavorite();
      }
      
      // Browse Media Button
      if (ev.target.closest('#browse-btn')) {
        const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);
        if (mappedPlayerId) {
          const event = new CustomEvent('hass-more-info', {
            detail: { entityId: mappedPlayerId },
            bubbles: true,
            composed: true
          });
          this.dispatchEvent(event);
        }
      }
      
      
      // Toggle Manual Favorite Form
      if (ev.target.closest('#toggle-manual-fav')) {
        const form = this.querySelector('#manual-fav-form');
        if (form) {
          form.style.display = form.style.display === 'none' ? 'flex' : 'none';
        }
      }
      
      // Save Manual Favorite
      if (ev.target.closest('#save-manual-fav')) {
        const nameInput = this.querySelector('#manual-fav-name');
        const inputSelect = this.querySelector('#manual-fav-input');
        const cmdInput = this.querySelector('#manual-fav-cmd');
        
        if (nameInput && inputSelect && cmdInput && nameInput.value && cmdInput.value) {
          const favorites = [...(this._config.favorites || JSON.parse(localStorage.getItem('control4_favorites') || '[]'))];
          
          const selectedInput = inputSelect.value;
          const mappedPlayerId = this.getMappedPlayerId(selectedInput);
          
          // Check for duplicates (by name or command)
          const exists = favorites.some(f => f.name === nameInput.value || f.media_title === cmdInput.value);
          
          if (!exists) {
            favorites.push({
              name: nameInput.value,
              zone: this.selectedZoneId, // Use current zone
              input: selectedInput,      // Use selected input
              player: mappedPlayerId,    // Use mapped player for that input
              media_title: cmdInput.value
            });
            
            this._config.favorites = favorites;
            localStorage.setItem('control4_favorites', JSON.stringify(favorites));
            
            // Clear form
            nameInput.value = '';
            cmdInput.value = '';
            this.querySelector('#manual-fav-form').style.display = 'none';
            
            this.render(true);
          }
        }
      }
      
      // Zone Joining (Click on Zone Chip)
      const zoneChip = ev.target.closest('.zone-chip');
      if (zoneChip) {
        const targetZoneId = zoneChip.getAttribute('data-zone');
        const isJoined = zoneChip.classList.contains('joined');
        
        const zoneState = this._hass.states[targetZoneId];
        const inputs = zoneState?.attributes?.source_list || [];
        
        if (isJoined) {
          // Unjoin: Set to configurable default input or fallback to first input
          let defaultInput = this._config.unjoin_default_input;
          if (!defaultInput || !inputs.includes(defaultInput)) {
            defaultInput = inputs.length > 0 ? inputs[0] : 'None';
          }
          
          this._optimisticSources[targetZoneId] = defaultInput;
          
          this._hass.callService('media_player', 'select_source', {
            entity_id: targetZoneId,
            source: defaultInput
          });
        } else {
          // Join: Set target zone to the SAME source as current zone
          this._optimisticSources[targetZoneId] = this.selectedInputName;
          
          this._hass.callService('media_player', 'select_source', {
            entity_id: targetZoneId,
            source: this.selectedInputName
          });
        }
        
        this.render(true);
      }
      
      // Source Player Controls
      if (ev.target.closest('#prev-btn')) {
        const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);
        if (mappedPlayerId) this._hass.callService('media_player', 'media_previous_track', { entity_id: mappedPlayerId });
      }
      if (ev.target.closest('#play-btn')) {
        const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);
        if (mappedPlayerId) {
          const playerState = this._hass.states[mappedPlayerId];
          const service = playerState?.state === 'playing' ? 'media_pause' : 'media_play';
          this._hass.callService('media_player', service, { entity_id: mappedPlayerId });
        }
      }
      if (ev.target.closest('#next-btn')) {
        const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);
        if (mappedPlayerId) this._hass.callService('media_player', 'media_next_track', { entity_id: mappedPlayerId });
      }
      
      // Favorite Chips
      const chip = ev.target.closest('.fav-chip');
      if (chip) {
        const index = parseInt(chip.getAttribute('data-index'));
        const favorites = this._config.favorites || JSON.parse(localStorage.getItem('control4_favorites') || '[]');
        
        // If clicked delete
        if (ev.target.tagName === 'HA-ICON' && ev.target.getAttribute('data-action') === 'delete') {
          favorites.splice(index, 1);
          this._config.favorites = favorites;
          localStorage.setItem('control4_favorites', JSON.stringify(favorites));
          this.render(true);
          ev.stopPropagation();
          return;
        }
        
        // Recall favorite
        const fav = favorites[index];
        if (fav) {
          this.selectedZoneId = fav.zone;
          this.selectedInputName = fav.input;
          this.render(true);
          
          // 1. Switch source on the amp
          this._hass.callService('media_player', 'select_source', {
            entity_id: fav.zone,
            source: fav.input
          });
          
          // 2. Tell the source player to play BY TITLE
          if (fav.player && fav.media_title) {
            setTimeout(() => {
              const cmd = fav.media_title.startsWith('play ') ? fav.media_title : `play ${fav.media_title}`;
              
              this._hass.callService('media_player', 'play_media', {
                entity_id: fav.player,
                media_content_id: cmd,
                media_content_type: 'custom'
              });
            }, 1000); // Give the amp a second to switch
          }
        }
      }
    });
  }
  
  saveFavorite() {
    const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);
    const mappedPlayerState = mappedPlayerId ? this._hass.states[mappedPlayerId] : null;
    
    const favorites = [...(this._config.favorites || JSON.parse(localStorage.getItem('control4_favorites') || '[]'))];
    let name = this.selectedInputName;
    let media_title = null;
    
    if (mappedPlayerState) {
      const trackTitle = mappedPlayerState.attributes.media_title;
      const artist = mappedPlayerState.attributes.media_artist;
      if (trackTitle) {
        name = artist ? `${trackTitle} - ${artist}` : trackTitle;
        media_title = trackTitle; // Save just the title for searching
      }
    }
    
    const newFav = {
      name: name,
      zone: this.selectedZoneId,
      input: this.selectedInputName,
      player: mappedPlayerId,
      media_title: media_title // Store the track title explicitly
    };
    
    // Check for duplicates before adding auto-favorite
    const exists = favorites.some(f => f.media_title === media_title && f.input === this.selectedInputName);
    
    if (!exists && media_title) {
      favorites.push(newFav);
      this._config.favorites = favorites;
      localStorage.setItem('control4_favorites', JSON.stringify(favorites));
      this.render(true); // Force re-render to show new chip
    }
  }
  
  updateVolatileStates() {
    const selectedZoneState = this._hass.states[this.selectedZoneId];
    if (!selectedZoneState) return;
    
    // Helper to get volume (including optimistic)
    const getZoneVol = (id) => this._optimisticVolumes[id] !== undefined ? this._optimisticVolumes[id] : Math.round((this._hass.states[id]?.attributes?.volume_level || 0) * 100);
    
    const vol = getZoneVol(this.selectedZoneId);
    
    // Helper to get mute state (including optimistic)
    const getZoneMute = (id) => this._optimisticMutes[id] !== undefined ? this._optimisticMutes[id] : this._hass.states[id]?.attributes?.is_volume_muted || false;
    
    const isMuted = getZoneMute(this.selectedZoneId);
    const isUnavailable = selectedZoneState.state === 'unavailable';
    const isOn = this.isZoneOn(selectedZoneState);
    const mappedPlayerId = this.getMappedPlayerId(this.selectedInputName);

    // Full re-render if mapped player or offline availability changed
    if (mappedPlayerId !== this._renderedMappedPlayerId || isUnavailable !== this._renderedUnavailable) {
      this.render(true);
      return;
    }
    
    const volSlider = this.querySelector('#volume-slider');
    const volText = this.querySelector('#vol-text');
    const muteBtn = this.querySelector('#mute-btn');
    const powerBtn = this.querySelector('#power-btn');
    
    if (volSlider && document.activeElement !== volSlider) {
      volSlider.value = vol;
      if (volText) volText.textContent = `${vol}%`;
    }
    
    if (muteBtn) {
      const icon = muteBtn.querySelector('ha-icon');
      if (icon) icon.setAttribute('icon', isMuted ? 'mdi:volume-off' : 'mdi:volume-high');
    }
    
    if (powerBtn) {
      powerBtn.style.color = isOn ? '#03a9f4' : 'var(--text-color-disabled)';
    }
    
    // Update media info dynamically
    const mediaContainer = this.querySelector('#media-info-container');
    const cardBg = this.querySelector('.card-bg');
    const cardEl = this.querySelector('.glass-card');
    
    if (mediaContainer && mappedPlayerId && this._hass.states[mappedPlayerId]) {
      const playerState = this._hass.states[mappedPlayerId];
      const title = playerState.attributes.media_title || 'Unknown Title';
      const artist = playerState.attributes.media_artist || 'Unknown Artist';
      const artwork = sanitizeArtworkUrl(playerState.attributes.entity_picture);
      
      const titleEl = mediaContainer.querySelector('.media-title');
      const artistEl = mediaContainer.querySelector('.media-artist');
      const artEl = mediaContainer.querySelector('.media-artwork');
      const playBtn = mediaContainer.querySelector('#play-btn ha-icon');
      
      if (titleEl) titleEl.textContent = title;
      if (artistEl) artistEl.textContent = artist;
      
      if (artEl) {
        if (artwork) {
          artEl.innerHTML = `<img src="${this.escapeHtml(artwork)}" style="width: 70px; height: 70px; border-radius: 8px; object-fit: cover; box-shadow: 0 4px 10px rgba(0,0,0,0.3);">`;
          if (cardBg) {
            cardBg.style.backgroundImage = `url('${artwork}')`;
            cardBg.style.display = 'block';
          }
          if (cardEl) cardEl.classList.add('has-artwork');
        } else {
          artEl.innerHTML = `
            <div style="width: 70px; height: 70px; border-radius: 8px; background: var(--glass-bg); display: flex; align-items: center; justify-content: center;">
              <ha-icon icon="mdi:music" style="color: var(--text-color-disabled); font-size: 30px;"></ha-icon>
            </div>
          `;
          if (cardBg) cardBg.style.display = 'none';
          if (cardEl) cardEl.classList.remove('has-artwork');
        }
      }
      
      if (playBtn) {
        playBtn.setAttribute('icon', playerState.state === 'playing' ? 'mdi:pause' : 'mdi:play');
      }
    } else {
      if (cardEl) cardEl.classList.remove('has-artwork');
      if (cardBg) cardBg.style.display = 'none';
    }
    
    // Update zone joining states dynamically
    const zoneChips = this.querySelectorAll('.zone-chip');
    zoneChips.forEach(chip => {
      const targetZoneId = chip.getAttribute('data-zone');
      const zoneState = this._hass.states[targetZoneId];
      const source = this._optimisticSources[targetZoneId] || zoneState?.attributes?.source;
      const isJoined = source === this.selectedInputName;
      
      if (isJoined) {
        chip.classList.add('joined');
      } else {
        chip.classList.remove('joined');
      }
    });
    
    // Update linked volumes dynamically
    const linkedSliders = this.querySelectorAll('.linked-vol-slider');
    linkedSliders.forEach(slider => {
      const targetZoneId = slider.getAttribute('data-zone');
      const zMuted = getZoneMute(targetZoneId);
      const zVol = getZoneVol(targetZoneId);
      
      const container = slider.closest('.vol-container');
      if (container) {
        const icon = container.querySelector('button ha-icon');
        if (icon) icon.setAttribute('icon', zMuted ? 'mdi:volume-off' : 'mdi:volume-high');
      }
      
      if (document.activeElement !== slider) {
        slider.value = zVol;
        const span = slider.nextElementSibling;
        if (span) span.textContent = `${zVol}%`;
      }
    });

    // Keep open EQ / DSP Preset modal controls synced with live HA state
    if (this._eqOpen) {
      this.querySelectorAll('#eq-panel .eq-ctl-select').forEach(sel => {
        if (document.activeElement === sel) return;
        const entId = sel.getAttribute('data-entity');
        const st = entId ? this._hass.states[entId] : null;
        if (st && st.state && sel.value !== st.state) {
          sel.value = st.state;
        }
      });
      let peqUpdated = false;
      this.querySelectorAll('#eq-panel .eq-ctl-number').forEach(numEl => {
        if (document.activeElement === numEl) return;
        const entId = numEl.getAttribute('data-entity');
        const st = entId ? this._hass.states[entId] : null;
        const val = st ? Number(st.state) : NaN;
        if (Number.isFinite(val) && Number(numEl.value) !== val) {
          numEl.value = val;
          if (numEl.classList.contains('geq-slider')) {
            const col = numEl.closest('.geq-col');
            const valEl = col ? col.querySelector('.geq-val') : null;
            if (valEl) valEl.textContent = `${val > 0 ? '+' : ''}${val}`;
            peqUpdated = true;
          } else {
            const span = numEl.nextElementSibling;
            if (span) span.textContent = `${val > 0 ? '+' : ''}${val}`;
          }
        }
      });
      if (peqUpdated) this.updateEqCurveSvg();
      this.querySelectorAll('#eq-panel .eq-ctl-switch').forEach(swEl => {
        if (document.activeElement === swEl) return;
        const entId = swEl.getAttribute('data-entity');
        const st = entId ? this._hass.states[entId] : null;
        if (st) {
          const isOn = st.state === 'on';
          if (swEl.checked !== isOn) swEl.checked = isOn;
        }
      });
    }
    
  }
}

// GUI Editor Class
class Control4CardEditor extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
  }

  set hass(hass) {
    this._hass = hass;
    
    if (!this._entityReg && !this._fetchingReg && hass && typeof hass.callWS === 'function') {
      this._fetchingReg = true;
      hass.callWS({ type: 'config/entity_registry/list' }).then(r => {
        this._entityReg = r;
        this._fetchingReg = false;
        this.render(true);
      }).catch(e => {
        this._entityReg = [];
        this._fetchingReg = false;
      });
    }
    
    this.render();
  }

  render(force = false) {
    if (!this._hass) return;
    if (!this._config) return; // Wait for config
    
    // Avoid blowing away innerHTML on every hass update
    if (!force && this.querySelector('#editor-zone-select')) {
      return;
    }
    
    // Find zones for the dropdown (optionally filtered by device_id)
    const deviceFilter = this._config.device_id || '';
    const deviceIds = new Set();
    let zones = [];
    if (this._entityReg) {
      const integrationEntities = this._entityReg.filter(e => e.platform === 'control4_mediaplayer');
      integrationEntities.forEach(e => { if (e.device_id) deviceIds.add(e.device_id); });
      zones = integrationEntities
        .filter(e => e.entity_id.startsWith('media_player.') && (!deviceFilter || e.device_id === deviceFilter))
        .map(e => e.entity_id)
        .filter(id => id in this._hass.states);
    }
    const deviceOptions = Array.from(deviceIds).map(did => {
      const dev = this._hass?.devices?.[did];
      const label = (dev && (dev.name_by_user || dev.name)) || did;
      return { id: did, label };
    });
    
    if (zones.length === 0) {
      const refZone = this._config.default_zone || Object.keys(this._hass.states).find(id => id.startsWith('media_player.') && this._hass.states[id].attributes.source_list);
      const refSourceList = refZone ? this._hass.states[refZone].attributes.source_list : [];
      zones = Object.keys(this._hass.states).filter(id => {
        if (!id.startsWith('media_player.')) return false;
        const state = this._hass.states[id];
        return state && JSON.stringify(state.attributes.source_list || []) === JSON.stringify(refSourceList);
      });
    }
    const selectedZone = this._config.default_zone || (zones.length > 0 ? zones[0] : '');
    
    let inputs = [];
    if (selectedZone && this._hass.states[selectedZone]) {
      inputs = this._hass.states[selectedZone].attributes.source_list || [];
    }
    
    const zoneLinkedInputs = (selectedZone && this._hass.states[selectedZone]?.attributes?.linked_inputs) || {};
    const mappings = { ...zoneLinkedInputs, ...(this._config.mappings || {}) };
    const allPlayers = Object.keys(this._hass.states).filter(id => id.startsWith('media_player.') && !zones.includes(id));

    this.innerHTML = `
      <div style="padding: 16px; color: var(--primary-text-color, white); background: var(--ha-card-background, var(--card-background-color, #1c1c1c)); border: 1px solid var(--ha-card-border-color, var(--divider-color, #444)); border-radius: 8px;">
        <h3 style="margin-top: 0; margin-bottom: 16px;">Control4 Card Configuration</h3>
        
        <div style="margin-bottom: 16px;">
          <label style="display: block; margin-bottom: 4px; font-size: 12px; color: var(--secondary-text-color, #aaa);">Card Title</label>
          <input id="editor-title" type="text" value="${escapeHtmlText(this._config.title || 'Control4 Command Center')}" style="width: 100%; padding: 8px; background: var(--card-background-color, #2c2c2c); color: var(--primary-text-color, white); border: 1px solid var(--ha-card-border-color, var(--divider-color, #444)); border-radius: 4px; box-sizing: border-box;">
        </div>

        ${deviceOptions.length > 1 ? `
        <div style="margin-bottom: 16px;">
          <label style="display: block; margin-bottom: 4px; font-size: 12px; color: var(--secondary-text-color, #aaa);">Amplifier / Chassis Filter (Optional)</label>
          <select id="editor-device-select" style="width: 100%; padding: 8px; background: var(--card-background-color, #2c2c2c); color: var(--primary-text-color, white); border: 1px solid var(--ha-card-border-color, var(--divider-color, #444)); border-radius: 4px; box-sizing: border-box;">
            <option value="" ${!deviceFilter ? 'selected' : ''}>All Amplifiers</option>
            ${deviceOptions.map(d => `<option value="${escapeHtmlText(d.id)}" ${d.id === deviceFilter ? 'selected' : ''}>${escapeHtmlText(d.label)}</option>`).join('')}
          </select>
        </div>` : ''}

        <div style="margin-bottom: 16px;">
          <label style="display: block; margin-bottom: 4px; font-size: 12px; color: var(--secondary-text-color, #aaa);">Default Zone</label>
          <select id="editor-zone-select" style="width: 100%; padding: 8px; background: var(--card-background-color, #2c2c2c); color: var(--primary-text-color, white); border: 1px solid var(--ha-card-border-color, var(--divider-color, #444)); border-radius: 4px; box-sizing: border-box;">
            ${zones.map(id => `<option value="${escapeHtmlText(id)}" ${id === selectedZone ? 'selected' : ''}>${escapeHtmlText(this._hass.states[id].attributes.friendly_name || id)}</option>`).join('')}
          </select>
        </div>
        
        <div style="margin-bottom: 16px;">
          <label style="display: block; margin-bottom: 4px; font-size: 12px; color: var(--secondary-text-color, #aaa);">Unjoin Default Input</label>
          <select id="editor-unjoin-input" style="width: 100%; padding: 8px; background: var(--card-background-color, #2c2c2c); color: var(--primary-text-color, white); border: 1px solid var(--ha-card-border-color, var(--divider-color, #444)); border-radius: 4px; box-sizing: border-box;">
            <option value="None" ${this._config.unjoin_default_input === 'None' ? 'selected' : ''}>None</option>
            ${inputs.map(input => `<option value="${escapeHtmlText(input)}" ${this._config.unjoin_default_input === input ? 'selected' : ''}>${escapeHtmlText(input)}</option>`).join('')}
          </select>
        </div>

        <div style="margin-bottom: 16px;">
          <label style="display: block; margin-bottom: 8px; font-size: 12px; color: var(--secondary-text-color, #aaa);">Input Mappings</label>
          ${inputs.map(input => `
            <div style="display: flex; align-items: center; margin-bottom: 8px;">
              <div style="flex: 1; font-size: 14px;">${escapeHtmlText(input)}</div>
              <div style="flex: 2;">
                <select class="player-select" data-input="${escapeHtmlText(input)}" style="width: 100%; padding: 6px; background: var(--card-background-color, #2c2c2c); color: var(--primary-text-color, white); border: 1px solid var(--ha-card-border-color, var(--divider-color, #444)); border-radius: 4px; box-sizing: border-box;">
                  <option value="">None</option>
                  ${allPlayers.map(id => `<option value="${escapeHtmlText(id)}" ${mappings[input] === id ? 'selected' : ''}>${escapeHtmlText(this._hass.states[id].attributes.friendly_name || id)}</option>`).join('')}
                </select>
              </div>
            </div>
          `).join('')}
        </div>
        
        <button id="save-btn" style="width: 100%; padding: 10px; background: var(--primary-color, #03a9f4); color: white; border: none; border-radius: 4px; font-weight: bold; cursor: pointer;">Save Configuration</button>
      </div>
    `;
    
    // Bind events
    const deviceSelect = this.querySelector('#editor-device-select');
    if (deviceSelect) {
      deviceSelect.addEventListener('change', (ev) => {
        const val = ev.target.value;
        const newConfig = { ...this._config };
        if (val) {
          newConfig.device_id = val;
        } else {
          delete newConfig.device_id;
        }
        delete newConfig.default_zone;
        this._config = newConfig;
        this.render(true);
        this.dispatchEvent(new CustomEvent('config-changed', {
          detail: { config: newConfig },
          bubbles: true,
          composed: true
        }));
      });
    }

    const zoneSelect = this.querySelector('#editor-zone-select');
    if (zoneSelect) {
      zoneSelect.addEventListener('change', (ev) => {
        const newConfig = { ...this._config, default_zone: ev.target.value };
        this._config.default_zone = ev.target.value; // Update local config too
        this.render(true); // Force re-render to update inputs
        this.dispatchEvent(new CustomEvent('config-changed', {
          detail: { config: newConfig },
          bubbles: true,
          composed: true
        }));
      });
    }
    
    const saveBtn = this.querySelector('#save-btn');
    if (saveBtn) {
      saveBtn.addEventListener('click', () => {
        const newConfig = { ...this._config };
        newConfig.mappings = {};
        
        newConfig.title = this.querySelector('#editor-title').value;
        const devSel = this.querySelector('#editor-device-select');
        if (devSel) {
          if (devSel.value) newConfig.device_id = devSel.value;
          else delete newConfig.device_id;
        }
        newConfig.unjoin_default_input = this.querySelector('#editor-unjoin-input').value;
        newConfig.default_zone = this.querySelector('#editor-zone-select').value;
        
        this.querySelectorAll('.player-select').forEach(select => {
          const input = select.getAttribute('data-input');
          const value = select.value;
          if (value) {
            newConfig.mappings[input] = value;
          }
        });
        
        this.dispatchEvent(new CustomEvent('config-changed', {
          detail: { config: newConfig },
          bubbles: true,
          composed: true
        }));
      });
    }
  }
}

customElements.define('control4-card-editor', Control4CardEditor);
customElements.define('control4-mediaplayer-card', Control4Card);

// Register card in the card picker
window.customCards = window.customCards || [];
const cardExists = window.customCards.some(c => c.type === "control4-mediaplayer-card");
if (!cardExists) {
  window.customCards.push({
    type: "control4-mediaplayer-card",
    name: "Control4 Media Player Card",
    preview: false,
    description: "A custom card to control Control4 media zones."
  });
}
