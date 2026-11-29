/**
 * Oelo Patterns Card - Simple JavaScript version
 * No build step required - works directly in Home Assistant
 */

class OeloPatternsCard extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._patterns = [];
    this._loading = false;
    this._error = null;
    this._hasLoaded = false;
    this._loadToken = 0;
    this._reloadPending = false;
  }

  setConfig(config) {
    if (!config.entity) throw new Error('Choose an Oelo light entity in the card editor');
    const entityChanged = this.entityId !== config.entity;
    this.config = { ...config };
    this.entityId = config.entity;
    if (entityChanged) {
      this._loadToken++;
      this._patterns = [];
      this._hasLoaded = false;
      this._loading = false;
      this._error = null;
      this._reloadPending = false;
    }
    if (this.content) {
      this.querySelector('h2').textContent = this.config.title || 'Oelo Patterns';
      if (entityChanged) this._loadPatterns();
    }
  }

  set hass(hass) {
    const previousHass = this._hass;
    this._hass = hass;
    if (this.content && this.isConnected) {
      this._subscribePatternUpdates();
      const previous = previousHass?.states?.[this.entityId];
      const current = hass?.states?.[this.entityId];
      const effectsChanged = JSON.stringify(previous?.attributes?.effect_list) !==
        JSON.stringify(current?.attributes?.effect_list);
      if (!previousHass || (!previous && current) || (!this._error && effectsChanged)) {
        this._loadPatterns();
      }
    }
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    if (!this.content) {
      this.innerHTML = `
        <ha-card>
          <div class="card-content">
            <div class="header">
              <h2></h2>
              <mwc-button 
                outlined 
                class="capture-btn" 
                title="Capture current pattern from controller (set pattern in Oelo app first)"
              >
                <ha-icon icon="mdi:content-save"></ha-icon>
                Capture Pattern
              </mwc-button>
            </div>
            <div class="patterns-list" id="patterns-list">
              <div class="loading">Loading patterns...</div>
            </div>
          </div>
        </ha-card>
      `;
      this.content = this.querySelector('.card-content');
      this.querySelector('h2').textContent = this.config.title || 'Oelo Patterns';
      this.patternsList = this.querySelector('#patterns-list');
      this.querySelector('.capture-btn').addEventListener('click', () => this._capturePattern());
      this._attachStyles();
    }
    this._subscribePatternUpdates();
    this._loadPatterns();
  }

  _subscribePatternUpdates() {
    if (this._patternUpdateSubscription || !this.isConnected || !this._hass?.connection?.subscribeEvents) return;

    const subscription = this._hass.connection.subscribeEvents(() => {
      if (this.isConnected) this._loadPatterns();
    }, 'oelo_lights_pattern_updated');
    this._patternUpdateSubscription = subscription;
    subscription.catch(error => {
      if (this._patternUpdateSubscription === subscription) this._patternUpdateSubscription = null;
      console.warn('Could not subscribe to Oelo pattern updates:', error);
    });
  }

  disconnectedCallback() {
    this._loadToken++;
    this._loading = false;
    this._reloadPending = false;
    const subscription = this._patternUpdateSubscription;
    this._patternUpdateSubscription = null;
    subscription?.then(unsubscribe => unsubscribe(), () => {});
  }

  _attachStyles() {
    if (document.getElementById('oelo-patterns-card-styles')) return;
    
    const style = document.createElement('style');
    style.id = 'oelo-patterns-card-styles';
    style.textContent = `
      oelo-patterns-card {
        display: block;
      }
      oelo-patterns-card ha-card {
        padding: 16px;
      }
      oelo-patterns-card .card-content {
        display: flex;
        flex-direction: column;
        gap: 16px;
      }
      oelo-patterns-card .header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 8px;
      }
      oelo-patterns-card .header h2 {
        margin: 0;
        font-size: 1.5rem;
        font-weight: 400;
        color: var(--primary-text-color);
      }
      oelo-patterns-card .capture-btn {
        --mdc-theme-primary: var(--primary-color);
      }
      oelo-patterns-card .patterns-list {
        display: flex;
        flex-direction: column;
        gap: 8px;
      }
      oelo-patterns-card .pattern-item {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 12px;
        background: var(--card-background-color, var(--primary-background-color));
        border: 1px solid var(--divider-color);
        border-radius: 4px;
        transition: box-shadow 0.2s;
      }
      oelo-patterns-card .pattern-item:hover {
        box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
      }
      oelo-patterns-card .pattern-info {
        flex: 1;
        min-width: 0;
      }
      oelo-patterns-card .pattern-name {
        font-size: 1rem;
        font-weight: 500;
        color: var(--primary-text-color);
        margin-bottom: 4px;
        word-break: break-word;
      }
      oelo-patterns-card .pattern-id {
        font-size: 0.75rem;
        color: var(--secondary-text-color);
        font-family: monospace;
        word-break: break-all;
      }
      oelo-patterns-card .pattern-actions {
        display: flex;
        gap: 4px;
        margin-left: 12px;
      }
      oelo-patterns-card .pattern-actions mwc-icon-button {
        --mdc-icon-button-size: 36px;
        --mdc-icon-size: 20px;
        color: var(--secondary-text-color);
      }
      oelo-patterns-card .pattern-actions mwc-icon-button:hover {
        color: var(--primary-color);
      }
      oelo-patterns-card .apply-btn {
        color: var(--success-color, #4caf50);
      }
      oelo-patterns-card .delete-btn {
        color: var(--error-color, #f44336);
      }
      oelo-patterns-card .empty-state {
        text-align: center;
        padding: 32px 16px;
        color: var(--secondary-text-color);
      }
      oelo-patterns-card .empty-state ha-icon {
        font-size: 48px;
        color: var(--disabled-text-color);
        margin-bottom: 16px;
      }
      oelo-patterns-card .empty-state p {
        margin: 8px 0;
      }
      oelo-patterns-card .empty-state .hint {
        font-size: 0.875rem;
        color: var(--disabled-text-color);
      }
      oelo-patterns-card .loading,
      oelo-patterns-card .error {
        text-align: center;
        padding: 32px 16px;
        color: var(--secondary-text-color);
      }
      oelo-patterns-card .error {
        color: var(--error-color, #f44336);
      }
      @media (max-width: 600px) {
        oelo-patterns-card .header {
          flex-direction: column;
          align-items: flex-start;
          gap: 12px;
        }
        oelo-patterns-card .capture-btn {
          width: 100%;
        }
        oelo-patterns-card .pattern-item {
          flex-direction: column;
          align-items: flex-start;
        }
        oelo-patterns-card .pattern-actions {
          width: 100%;
          justify-content: flex-end;
          margin-left: 0;
          margin-top: 8px;
        }
      }
    `;
    document.head.appendChild(style);
  }

  async _loadPatterns() {
    if (!this._hass || !this.entityId || !this.isConnected) return;
    if (this._loading) {
      this._reloadPending = true;
      return;
    }
    if (!this._hass.states?.[this.entityId]) {
      this._error = `Entity ${this.entityId} was not found. Choose the correct zone in the card editor.`;
      this._updateDisplay();
      return;
    }

    const token = ++this._loadToken;
    let shouldRender = !this._hasLoaded || this._error !== null;
    this._loading = true;
    this._error = null;
    if (!this._hasLoaded) this._updateDisplay();

    try {
      const response = await this._hass.callWS({
        type: 'call_service',
        domain: 'oelo_lights',
        service: 'list_effects',
        service_data: { entity_id: this.entityId },
        return_response: true,
      });
      if (token !== this._loadToken) return;
      const patterns = response.response?.patterns || [];
      shouldRender = shouldRender || JSON.stringify(patterns) !== JSON.stringify(this._patterns);
      this._patterns = patterns;
      this._hasLoaded = true;
    } catch (error) {
      if (token !== this._loadToken) return;
      shouldRender = true;
      this._error = error.message || 'Failed to load patterns';
    } finally {
      if (token === this._loadToken) {
        this._loading = false;
        if (shouldRender) this._updateDisplay();
        const reload = this._reloadPending;
        this._reloadPending = false;
        if (reload && !this._error) this._loadPatterns();
      }
    }
  }

  _updateDisplay() {
    if (!this.patternsList) return;

    if (this._loading && !this._hasLoaded) {
      this.patternsList.innerHTML = '<div class="loading">Loading patterns...</div>';
      return;
    }

    if (this._error) {
      this.patternsList.innerHTML = `<div class="error" role="alert">${this._escapeHtml(this._error)}</div>
        <mwc-button class="retry-btn">Retry</mwc-button>`;
      this.patternsList.querySelector('.retry-btn').addEventListener('click', () => this._loadPatterns());
      return;
    }

    if (this._patterns.length === 0) {
      this.patternsList.innerHTML = `
        <div class="empty-state">
          <ha-icon icon="mdi:lightbulb-outline"></ha-icon>
          <p>No patterns captured yet</p>
          <p class="hint"><strong>Workflow:</strong><br>1) Create/set pattern in Oelo app<br>2) Click "Capture Pattern" to save it here</p>
        </div>
      `;
      return;
    }

    this.patternsList.innerHTML = this._patterns.map((pattern) => `
      <div class="pattern-item" data-pattern-id="${this._escapeHtml(pattern.id)}">
        <div class="pattern-info">
          <div class="pattern-name">${this._escapeHtml(pattern.name)}</div>
          <div class="pattern-id">${this._escapeHtml(pattern.id)}</div>
        </div>
        <div class="pattern-actions">
          <mwc-icon-button 
            class="apply-btn" 
            title="Apply Pattern"
            data-pattern-id="${this._escapeHtml(pattern.id)}"
          >
            <ha-icon icon="mdi:play"></ha-icon>
          </mwc-icon-button>
          <mwc-icon-button 
            class="rename-btn" 
            title="Rename Pattern"
            data-pattern-id="${this._escapeHtml(pattern.id)}"
            data-pattern-name="${this._escapeHtml(pattern.name)}"
          >
            <ha-icon icon="mdi:pencil"></ha-icon>
          </mwc-icon-button>
          <mwc-icon-button 
            class="delete-btn" 
            title="Delete Pattern"
            data-pattern-id="${this._escapeHtml(pattern.id)}"
            data-pattern-name="${this._escapeHtml(pattern.name)}"
          >
            <ha-icon icon="mdi:delete"></ha-icon>
          </mwc-icon-button>
        </div>
      </div>
    `).join('');

    // Attach event listeners
    this.patternsList.querySelectorAll('.apply-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const patternId = e.currentTarget.dataset.patternId;
        this._applyPattern(patternId);
      });
    });

    this.patternsList.querySelectorAll('.rename-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const patternId = e.currentTarget.dataset.patternId;
        const patternName = e.currentTarget.dataset.patternName;
        this._renamePattern({ id: patternId, name: patternName });
      });
    });

    this.patternsList.querySelectorAll('.delete-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const patternId = e.currentTarget.dataset.patternId;
        const patternName = e.currentTarget.dataset.patternName;
        this._deletePattern(patternId, patternName);
      });
    });
  }

  async _capturePattern() {
    if (!this._hass?.states?.[this.entityId]) {
      await this._loadPatterns();
      return;
    }
    // Remind user to set pattern in Oelo app first
    const confirmed = confirm(
      'Make sure you have set your desired pattern in the Oelo app first.\n\n' +
      'Click OK to capture the current pattern from the controller.'
    );
    
    if (!confirmed) return;
    
    const patternName = prompt('Enter a name for this pattern (optional):');
    if (patternName === null) return;
    
    try {
      await this._hass.callService('oelo_lights', 'capture_effect', {
        entity_id: this.entityId,
        effect_name: patternName.trim() || undefined,
      }, undefined, false);
      
      this._showNotification('Pattern captured successfully!', 'success');
      await this._loadPatterns();
    } catch (error) {
      this._error = `Error capturing pattern: ${error.message}`;
      this._updateDisplay();
      this._showNotification(this._error, 'error');
    }
  }

  async _applyPattern(patternId) {
    try {
      await this._hass.callService('oelo_lights', 'apply_effect', {
        entity_id: this.entityId,
        effect_id: patternId,
      }, undefined, false);
      
      this._showNotification('Pattern applied!', 'success');
    } catch (error) {
      this._showNotification(`Error applying pattern: ${error.message}`, 'error');
    }
  }

  async _renamePattern(pattern) {
    const newName = prompt('Enter new name for pattern:', pattern.name);
    
    if (!newName || newName.trim() === '') {
      return;
    }

    try {
      await this._hass.callService('oelo_lights', 'rename_effect', {
        entity_id: this.entityId,
        effect_id: pattern.id,
        new_name: newName.trim(),
      }, undefined, false);
      
      this._showNotification('Pattern renamed!', 'success');
      await this._loadPatterns();
    } catch (error) {
      this._showNotification(`Error renaming pattern: ${error.message}`, 'error');
    }
  }

  async _deletePattern(patternId, patternName) {
    if (!confirm(`Are you sure you want to delete "${patternName}"?`)) {
      return;
    }

    try {
      await this._hass.callService('oelo_lights', 'delete_effect', {
        entity_id: this.entityId,
        effect_id: patternId,
      }, undefined, false);
      
      this._showNotification('Pattern deleted!', 'success');
      await this._loadPatterns();
    } catch (error) {
      this._showNotification(`Error deleting pattern: ${error.message}`, 'error');
    }
  }

  _showNotification(message, type = 'info') {
    const event = new CustomEvent('hass-notification', {
      bubbles: true,
      cancelable: false,
      composed: true,
      detail: {
        message,
        notification_id: `oelo-patterns-${Date.now()}`,
        type,
      },
    });
    this.dispatchEvent(event);
  }

  _escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
  }

  getCardSize() {
    return 3;
  }

  static getConfigElement() {
    return document.createElement('oelo-patterns-card-editor');
  }

  static getStubConfig(hass) {
    const entity = Object.entries(hass?.states || {}).find(([id, state]) =>
      id.startsWith('light.') && `${id} ${state.attributes?.friendly_name || ''}`.toLowerCase().includes('oelo')
    );
    return {
      type: 'custom:oelo-patterns-card',
      entity: entity?.[0] || '',
    };
  }
}

class OeloPatternsCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.shadowRoot.innerHTML = `
      <style>
        label { display: flex; flex-direction: column; gap: 8px; margin: 16px 0; }
        input { padding: 12px; font: inherit; color: var(--primary-text-color);
          background: var(--card-background-color, white); border: 1px solid var(--divider-color, #888);
          border-radius: 4px; }
        p { color: var(--secondary-text-color); }
      </style>
      <label for="entity">Zone light entity
        <input id="entity" list="entities" placeholder="light.oelo_lights_ha_zone_1" autocomplete="off">
      </label>
      <datalist id="entities"></datalist>
      <p>Choose or enter the actual light entity for this zone.</p>
      <label for="title">Title <input id="title" placeholder="Oelo Patterns"></label>
    `;
    for (const field of ['entity', 'title']) {
      this.shadowRoot.getElementById(field).addEventListener('change', event => {
        this._config = { ...this._config, [field]: event.target.value.trim() };
        this.dispatchEvent(new CustomEvent('config-changed', {
          bubbles: true, composed: true, detail: { config: this._config },
        }));
      });
    }
  }

  setConfig(config) {
    this._config = { ...config };
    for (const field of ['entity', 'title']) this.shadowRoot.getElementById(field).value = config[field] || '';
  }

  set hass(hass) {
    const options = Object.entries(hass?.states || {}).filter(([id]) => id.startsWith('light.')).map(([id, state]) => {
      const option = document.createElement('option');
      option.value = id;
      option.textContent = state.attributes?.friendly_name || id;
      return option;
    });
    this.shadowRoot.getElementById('entities').replaceChildren(...options);
  }
}

if (!customElements.get('oelo-patterns-card')) customElements.define('oelo-patterns-card', OeloPatternsCard);
if (!customElements.get('oelo-patterns-card-editor')) customElements.define('oelo-patterns-card-editor', OeloPatternsCardEditor);

// Register card with Home Assistant
window.customCards = window.customCards || [];
if (!window.customCards.some(card => card.type === 'oelo-patterns-card')) window.customCards.push({
  type: 'oelo-patterns-card',
  name: 'Oelo Patterns',
  description: 'Manage Oelo light patterns',
  preview: true,
  documentationURL: 'https://github.com/rogersmj/oelo_lights_ha',
});
