const tg = window.Telegram?.WebApp;
if (tg) {
    tg.expand();
    tg.ready();
}
const PAGE_SIZE = 48;

const state = {
    folders: [],
    tags: [],
    files: [],
    rootId: null,
    currentFolderId: null,
    mediaToken: '',
    total: 0,
    offset: 0,
    hasMore: false,
    query: '',
    tag: '',
};

/* ------------------------------------------------------------------ */
/* сеть                                                               */
/* ------------------------------------------------------------------ */

async function api(endpoint, options = {}) {
    const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
    if (tg?.initData) headers['X-Telegram-Init-Data'] = tg.initData;

    const res = await fetch(endpoint, { ...options, headers });

    if (res.status === 401) {
        let reason = '';
        try {
            const body = await res.json();
            if (body && body.reason) reason = ` [${body.reason}]`;
        } catch (_) { /* не json */ }
        notify(`Ошибка авторизации${reason}. Перезапустите приложение.`);
        throw new Error(`Unauthorized${reason}`);
    }
    if (!res.ok) {
        let message = `Ошибка ${res.status}`;
        let body = null;
        try {
            body = await res.json();
            if (body.error) message = body.error;
        } catch (_) { /* not json */ }
        const error = new Error(message);
        error.status = res.status;
        error.body = body;
        throw error;
    }
    return res.json();
}

function notify(text) {
    if (tg?.showAlert) tg.showAlert(text);
    else alert(text);
}

/* ------------------------------------------------------------------ */
/* загрузка состояния                                                 */
/* ------------------------------------------------------------------ */

async function loadAll() {
    try {
        await ensureMediaToken();
        const [foldersData, tagsData] = await Promise.all([
            api('/api/folders'),
            api('/api/tags'),
        ]);
        state.folders = foldersData.folders;
        state.rootId = foldersData.root_id;
        if (state.currentFolderId === null) {
            state.currentFolderId = foldersData.root_id;
        }
        state.tags = tagsData.tags;
        renderFolders();
        renderTags();
        await loadFiles(true);
    } catch (err) {
        console.error(err);
    }
}

async function ensureMediaToken(force) {
    if (state.mediaToken && !force) return state.mediaToken;
    const data = await api('/api/media-token', { method: 'POST', body: '{}' });
    state.mediaToken = data.token;
    return state.mediaToken;
}

function thumbUrl(file) {
    const token = encodeURIComponent(state.mediaToken || '');
    return `/api/files/${file.id}/thumb?w=320&t=${token}`;
}

async function loadFiles(reset) {
    if (reset) {
        state.offset = 0;
        state.files = [];
    }
    try {
        const params = new URLSearchParams();
        if (state.currentFolderId) params.set('folder_id', state.currentFolderId);
        if (state.query) params.set('q', state.query);
        if (state.tag) params.set('tag', state.tag);
        params.set('limit', PAGE_SIZE);
        params.set('offset', state.offset);

        const data = await api('/api/files?' + params.toString());
        state.files = reset ? data.files : state.files.concat(data.files);
        state.total = data.total;
        state.hasMore = data.has_more;
        state.currentFolderId = data.current_folder_id;

        const folder = findFolder(state.currentFolderId);
        el('currentFolderName').textContent = state.query
            ? `Поиск: ${state.query}`
            : (folder ? folder.name : 'Мои файлы');

        el('btnDeleteFolder').classList.toggle(
            'hidden',
            state.query !== '' || state.tag !== '' || state.currentFolderId === state.rootId,
        );

        el('filesCount').textContent = `${state.total} ${plural(state.total, 'файл', 'файла', 'файлов')}`;

        const filterLabel = el('activeFilterText');
        if (state.tag) {
            filterLabel.textContent = `#${state.tag}`;
            el('btnClearFilter').classList.remove('hidden');
        } else {
            el('btnClearFilter').classList.add('hidden');
        }

        renderFiles();
        renderFolders();
    } catch (err) {
        console.error(err);
        notify(`Не удалось загрузить файлы: ${err.message}`);
    }
}

/* ------------------------------------------------------------------ */
/* отрисовка                                                          */
/* ------------------------------------------------------------------ */

function el(id) {
    return document.getElementById(id);
}

function plural(n, one, few, many) {
    const mod10 = n % 10;
    const mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return one;
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return few;
    return many;
}

function findFolder(id, list = state.folders) {
    for (const folder of list) {
        if (folder.id === id) return folder;
        const found = findFolder(id, folder.children || []);
        if (found) return found;
    }
    return null;
}

function flattenFolders(list = state.folders, depth = 0, out = []) {
    for (const folder of list) {
        out.push({ id: folder.id, name: folder.name, depth });
        flattenFolders(folder.children || [], depth + 1, out);
    }
    return out;
}

function renderFolders() {
    const container = el('foldersList');
    container.innerHTML = '';

    flattenFolders().forEach((folder) => {
        const active = folder.id === state.currentFolderId && !state.tag;
        const div = document.createElement('div');
        div.className = active ? 'nav-item active' : 'nav-item';
        div.style.paddingLeft = `${8 + folder.depth * 14}px`;
        div.textContent = `📁 ${folder.name}`;
        div.onclick = () => {
            state.tag = '';
            state.currentFolderId = folder.id;
            closeSidebar();
            loadFiles(true);
        };
        container.appendChild(div);
    });
}

function renderTags() {
    const container = el('tagsList');
    container.innerHTML = '';

    if (!state.tags.length) {
        container.innerHTML = '<p class="nav-empty">Пока нет тегов</p>';
        return;
    }

    state.tags.forEach((tag) => {
        const active = state.tag.toLowerCase() === tag.name.toLowerCase();
        const div = document.createElement('div');
        div.className = active ? 'nav-item active' : 'nav-item';
        div.textContent = `#${tag.name} · ${tag.count}`;
        div.onclick = () => {
            state.tag = active ? '' : tag.name;
            closeSidebar();
            loadFiles(true);
        };
        container.appendChild(div);
    });
}

function iconFor(file) {
    if (file.file_type === 'photo') return '🖼️';
    if (file.file_type === 'video') return '🎬';
    if (file.file_type === 'audio') return '🎵';
    return '📄';
}

function renderFiles() {
    const grid = el('filesGrid');
    grid.innerHTML = '';

    el('emptyState').classList.toggle('hidden', state.files.length > 0);
    el('btnMore').classList.toggle('hidden', !state.hasMore);

    state.files.forEach((file) => grid.appendChild(fileCard(file)));

    if (state.hasMore) {
        el('btnMore').onclick = async () => {
            state.offset += PAGE_SIZE;
            await loadFiles(false);
        };
    }
}

function fileCard(file) {
    const card = document.createElement('div');
    card.className = 'card';

    const preview = document.createElement('div');
    preview.className = 'card-preview';

    if (file.has_preview) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.alt = file.file_name;
        img.className = 'card-img';
        img.src = thumbUrl(file);
        img.onerror = async () => {
            // Токен мог истечь: обновляем его один раз и пробуем снова.
            if (!img.dataset.retried) {
                img.dataset.retried = '1';
                try {
                    await ensureMediaToken(true);
                    img.src = thumbUrl(file);
                    return;
                } catch (_) { /* падаем в иконку */ }
            }
            img.remove();
            preview.innerHTML = `<span class="card-icon">${iconFor(file)}</span>`;
        };
        img.onclick = () => openLightbox(img.src);
        preview.appendChild(img);
    } else {
        preview.innerHTML = `<span class="card-icon">${iconFor(file)}</span>`;
    }

    if (file.status === 'broken') {
        const badge = document.createElement('span');
        badge.className = 'badge-broken';
        badge.textContent = 'битый';
        preview.appendChild(badge);
    }

    if (file.tags.length) {
        const tagsRow = document.createElement('div');
        tagsRow.className = 'card-tags';
        file.tags.slice(0, 2).forEach((tag) => {
            const chip = document.createElement('span');
            chip.className = 'tag-chip';
            chip.textContent = `#${tag}`;
            tagsRow.appendChild(chip);
        });
        preview.appendChild(tagsRow);
    }

    const body = document.createElement('div');
    body.className = 'card-body';

    const name = document.createElement('div');
    name.className = 'card-name';
    name.title = file.file_name;
    name.textContent = file.file_name;

    const meta = document.createElement('div');
    meta.className = 'card-meta';
    meta.textContent = formatSize(file.file_size);

    const actions = document.createElement('div');
    actions.className = 'card-actions';
    actions.innerHTML = `
        <button data-action="send" class="btn btn-primary btn-xs" title="Отправить в чат">📤</button>
        <button data-action="more" class="btn btn-ghost btn-xs" title="Ещё">⋯</button>
    `;

    actions.querySelector('[data-action="send"]').onclick = () => sendFile(file);
    actions.querySelector('[data-action="more"]').onclick = () => openFileMenu(file);

    body.append(name, meta, actions);
    card.append(preview, body);
    return card;
}

function formatSize(bytes) {
    if (!bytes) return '—';
    const k = 1024;
    const sizes = ['Б', 'КБ', 'МБ', 'ГБ'];
    const i = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), sizes.length - 1);
    return `${parseFloat((bytes / Math.pow(k, i)).toFixed(2))} ${sizes[i]}`;
}

/* ------------------------------------------------------------------ */
/* модалки                                                            */
/* ------------------------------------------------------------------ */

function openModal(html, mount) {
    el('modalBody').innerHTML = html;
    el('modal').classList.remove('hidden');
    if (mount) mount(el('modalBody'));
}

function closeModal() {
    el('modal').classList.add('hidden');
    el('modalBody').innerHTML = '';
}

el('modal').onclick = (event) => {
    if (event.target === el('modal')) closeModal();
};

function openFileMenu(file) {
    const actions = [
        ['Отправить в чат', () => { closeModal(); sendFile(file); }],
        ['Переименовать', () => { closeModal(); renameFile(file); }],
        ['Теги', () => { closeModal(); editTags(file); }],
        ['Переместить', () => { closeModal(); moveFile(file); }],
        ['Проверить доступность', () => { closeModal(); checkFile(file); }],
        ['Удалить', () => { closeModal(); deleteFile(file); }],
    ];

    openModal(
        `<p class="modal-title">${escapeHtml(file.file_name)}</p>
         <p class="modal-sub">${formatSize(file.file_size)} · проверено: ${file.last_checked_at ? formatDate(file.last_checked_at) : 'никогда'}</p>
         <div class="menu">
            ${actions.map(([label], i) => `
                <button data-i="${i}" class="menu-item${label === 'Удалить' ? ' danger' : ''}">${label}</button>`).join('')}
         </div>
         <div class="modal-actions">
            <button data-close class="btn btn-ghost">Отмена</button>
         </div>`,
        (root) => {
            root.querySelectorAll('[data-i]').forEach((btn) => {
                btn.onclick = () => actions[Number(btn.dataset.i)][1]();
            });
            root.querySelector('[data-close]').onclick = closeModal;
        },
    );
}

function renameFile(file) {
    const base = file.file_name.replace(/\.[^.]+$/, '');
    openModal(
        `<p class="modal-title">Переименовать</p>
         <p class="modal-sub">Расширение указывать не обязательно.</p>
         <input id="renameInput" class="input" value="${escapeAttr(base)}">
         <div class="modal-actions">
            <button id="renameCancel" class="btn btn-ghost">Отмена</button>
            <button id="renameOk" class="btn btn-primary">Сохранить</button>
         </div>`,
        (root) => {
            const input = root.querySelector('#renameInput');
            input.focus();
            input.setSelectionRange(input.value.length, input.value.length);
            root.querySelector('#renameCancel').onclick = closeModal;
            root.querySelector('#renameOk').onclick = async () => {
                const value = input.value.trim();
                if (!value) return;
                closeModal();
                try {
                    await api('/api/files/rename', {
                        method: 'POST',
                        body: JSON.stringify({ file_id: file.id, name: value }),
                    });
                    await loadFiles(true);
                } catch (err) {
                    notify(`Не удалось переименовать: ${err.message}`);
                }
            };
        },
    );
}

function editTags(file) {
    const current = [...file.tags];

    const chips = (tags) => tags.map((tag, i) => `
        <span class="chip">
            #${escapeHtml(tag)}
            <button data-remove="${i}" class="chip-x">&times;</button>
        </span>`).join('');

    openModal(
        `<p class="modal-title">Теги</p>
         <p class="hint">Максимум 10. Введите тег и нажмите Enter или «+»</p>
         <div id="tagChips" class="chip-list"></div>
         <div class="tag-input-row">
            <input id="tagInput" class="input" placeholder="новый тег">
            <button id="tagAdd" class="btn btn-ghost" title="Добавить">+</button>
         </div>
         <div id="tagSuggestions" class="suggestions"></div>
         <div class="modal-actions">
            <button id="tagCancel" class="btn btn-ghost">Отмена</button>
            <button id="tagOk" class="btn btn-primary">Сохранить</button>
         </div>`,
        (root) => {
            const input = root.querySelector('#tagInput');
            const chipsBox = root.querySelector('#tagChips');
            const suggestions = root.querySelector('#tagSuggestions');

            const paint = () => {
                chipsBox.innerHTML = chips(current) || '<span class="hint">без тегов</span>';
                chipsBox.querySelectorAll('[data-remove]').forEach((btn) => {
                    btn.onclick = () => {
                        current.splice(Number(btn.dataset.remove), 1);
                        paint();
                    };
                });

                const remaining = state.tags
                    .map((t) => t.name)
                    .filter((name) => !current.some((t) => t.toLowerCase() === name.toLowerCase()))
                    .slice(0, 8);
                suggestions.innerHTML = remaining
                    .map((name) => `<button data-suggest="${escapeAttr(name)}" class="suggestion">#${escapeHtml(name)}</button>`)
                    .join('');
                suggestions.querySelectorAll('[data-suggest]').forEach((btn) => {
                    btn.onclick = () => add(btn.dataset.suggest);
                });
            };

            const add = (raw) => {
                const name = String(raw).trim().replace(/^#/, '').slice(0, 32);
                if (!name) return;
                if (current.some((t) => t.toLowerCase() === name.toLowerCase())) return;
                if (current.length >= 10) {
                    notify('Не больше 10 тегов на файл.');
                    return;
                }
                current.push(name);
                input.value = '';
                paint();
            };

            input.onkeydown = (event) => {
                if (event.key === 'Enter') {
                    event.preventDefault();
                    add(input.value);
                }
            };
            root.querySelector('#tagAdd').onclick = () => {
                add(input.value);
                input.focus();
            };
            root.querySelector('#tagCancel').onclick = closeModal;
            root.querySelector('#tagOk').onclick = async () => {
                // Несохранённый текст в поле — тоже тег: иначе он молча теряется.
                // Пустой список допустим: так теги снимаются все сразу.
                add(input.value);
                closeModal();
                try {
                    const data = await api('/api/files/tags', {
                        method: 'POST',
                        body: JSON.stringify({ file_id: file.id, tags: current }),
                    });
                    file.tags = data.tags;
                    await loadAll();
                    notify(
                        data.tags.length
                            ? `Теги сохранены: ${data.tags.map((t) => '#' + t).join(' ')}`
                            : 'Все теги сняты.',
                    );
                } catch (err) {
                    notify(`Не удалось сохранить теги: ${err.message}`);
                }
            };

            paint();
            input.focus();
        },
    );
}

function moveFile(file) {
    const options = flattenFolders();
    openModal(
        `<p class="modal-title">Переместить в папку</p>
         <p class="modal-sub">${escapeHtml(file.file_name)}</p>
         <div class="picker">
            ${options.map((folder) => `
                <button data-folder="${folder.id}" style="padding-left:${8 + folder.depth * 14}px"
                        class="menu-item">
                    📁 ${escapeHtml(folder.name)}
                </button>`).join('')}
         </div>
         <div class="modal-actions">
            <button data-close class="btn btn-ghost">Отмена</button>
         </div>`,
        (root) => {
            root.querySelectorAll('[data-folder]').forEach((btn) => {
                btn.onclick = async () => {
                    closeModal();
                    try {
                        await api('/api/files/move', {
                            method: 'POST',
                            body: JSON.stringify({
                                file_id: file.id,
                                folder_id: Number(btn.dataset.folder),
                            }),
                        });
                        await loadFiles(true);
                    } catch (err) {
                        notify(`Не удалось переместить: ${err.message}`);
                    }
                };
            });
            root.querySelector('[data-close]').onclick = closeModal;
        },
    );
}

function deleteFile(file) {
    openModal(
        `<p class="modal-title">Удалить файл?</p>
         <p class="modal-sub">${escapeHtml(file.file_name)}</p>
         <p class="modal-text">Запись исчезнет из каталога. Сообщение в Telegram может остаться — это каталог, а не хранилище.</p>
         <div class="modal-actions">
            <button id="delCancel" class="btn btn-ghost">Отмена</button>
            <button id="delOk" class="btn btn-danger">Удалить</button>
         </div>`,
        (root) => {
            root.querySelector('#delCancel').onclick = closeModal;
            root.querySelector('#delOk').onclick = async () => {
                closeModal();
                try {
                    await api('/api/files/delete', {
                        method: 'POST',
                        body: JSON.stringify({ file_id: file.id }),
                    });
                    await loadAll();
                } catch (err) {
                    notify(`Не удалось удалить: ${err.message}`);
                }
            };
        },
    );
}

function deleteCurrentFolder() {
    const folder = findFolder(state.currentFolderId);
    if (!folder) return;

    openModal(
        `<p class="modal-title">Удалить папку?</p>
         <p class="modal-sub">${escapeHtml(folder.name)}</p>
         <p class="modal-text">Если внутри есть файлы, приложение спросит подтверждение и удалит всё содержимое.</p>
         <div class="modal-actions">
            <button id="folderDelCancel" class="btn btn-ghost">Отмена</button>
            <button id="folderDelOk" class="btn btn-danger">Удалить</button>
         </div>`,
        (root) => {
            root.querySelector('#folderDelCancel').onclick = closeModal;
            root.querySelector('#folderDelOk').onclick = async () => {
                closeModal();
                try {
                    await deleteFolder(folder.id, false);
                    state.currentFolderId = state.rootId;
                    await loadAll();
                } catch (err) {
                    if (err.status === 400 && err.body && err.body.requires_force) {
                        confirmCascadeDelete(folder, err.body);
                        return;
                    }
                    notify(`Не удалось удалить папку: ${err.message}`);
                }
            };
        },
    );
}

function deleteFolder(folderId, force) {
    return api('/api/folders/delete', {
        method: 'POST',
        body: JSON.stringify({ folder_id: folderId, force }),
    });
}

function pluralize(n, one, few, many) {
    return `${n} ${plural(n, one, few, many)}`;
}

function confirmCascadeDelete(folder, counts) {
    const files = pluralize(counts.files, 'файл', 'файла', 'файлов');
    const folders = pluralize(counts.folders, 'подпапка', 'подпапки', 'подпапок');

    openModal(
        `<p class="modal-title">Удалить всё содержимое?</p>
         <p class="modal-sub">${escapeHtml(folder.name)}</p>
         <p class="modal-text">
            Внутри: <b>${files}</b> и <b>${folders}</b>.
            Файлы исчезнут из каталога, вложенные папки тоже будут удалены.
            Действие необратимо.
         </p>
         <div class="modal-actions">
            <button id="cascadeCancel" class="btn btn-ghost">Отмена</button>
            <button id="cascadeOk" class="btn btn-danger">Удалить всё</button>
         </div>`,
        (root) => {
            root.querySelector('#cascadeCancel').onclick = closeModal;
            root.querySelector('#cascadeOk').onclick = async () => {
                closeModal();
                try {
                    const result = await deleteFolder(folder.id, true);
                    state.currentFolderId = state.rootId;
                    await loadAll();
                    notify(
                        `Удалено: ${pluralize(result.files, 'файл', 'файла', 'файлов')}, ` +
                        `${pluralize(result.folders, 'папка', 'папки', 'папок')}.`,
                    );
                } catch (err) {
                    notify(`Не удалось удалить: ${err.message}`);
                }
            };
        },
    );
}

function createFolder() {
    openModal(
        `<p class="modal-title">Новая папка</p>
         <p class="modal-sub">Будет создана внутри текущей папки.</p>
         <input id="folderInput" class="input" placeholder="Название">
         <div class="modal-actions">
            <button id="folderCancel" class="btn btn-ghost">Отмена</button>
            <button id="folderOk" class="btn btn-primary">Создать</button>
         </div>`,
        (root) => {
            const input = root.querySelector('#folderInput');
            input.focus();
            root.querySelector('#folderCancel').onclick = closeModal;
            root.querySelector('#folderOk').onclick = async () => {
                const name = input.value.trim();
                if (!name) return;
                closeModal();
                try {
                    await api('/api/folders', {
                        method: 'POST',
                        body: JSON.stringify({ name, parent_id: state.currentFolderId }),
                    });
                    await loadAll();
                } catch (err) {
                    notify(`Не удалось создать папку: ${err.message}`);
                }
            };
        },
    );
}

/* ------------------------------------------------------------------ */
/* лайтбокс / действия                                                */
/* ------------------------------------------------------------------ */

function openLightbox(src) {
    el('lightboxImg').src = src;
    el('lightbox').classList.remove('hidden');
}

el('lightboxClose').onclick = () => {
    el('lightbox').classList.add('hidden');
    el('lightboxImg').src = '';
};
el('lightbox').onclick = (event) => {
    if (event.target === el('lightbox')) el('lightboxClose').onclick();
};

function formatDate(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '—';
    return date.toLocaleString('ru-RU', {
        day: '2-digit', month: '2-digit', year: '2-digit',
        hour: '2-digit', minute: '2-digit',
    });
}

const CHECK_MESSAGES = {
    ok: 'Файл доступен в Telegram.',
    broken: 'Файл недоступен: Telegram его больше не отдаёт.',
    unverified: 'Проверить нельзя: файл больше 20 МБ.',
    retry: 'Не удалось проверить, попробуйте позже.',
};

async function checkFile(file) {
    try {
        const data = await api('/api/files/check', {
            method: 'POST',
            body: JSON.stringify({ file_id: file.id }),
        });
        notify(CHECK_MESSAGES[data.result] || data.result);
        await loadFiles(true);
    } catch (err) {
        notify(`Ошибка проверки: ${err.message}`);
    }
}

async function sendFile(file) {
    try {
        await api('/api/files/send', {
            method: 'POST',
            body: JSON.stringify({ file_id: file.id }),
        });
        notify('Файл отправлен в чат.');
    } catch (err) {
        notify(`Не удалось отправить: ${err.message}`);
        await loadFiles(true);
    }
}

/* ------------------------------------------------------------------ */
/* утилиты и обработчики                                              */
/* ------------------------------------------------------------------ */

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text ?? '';
    return div.innerHTML;
}

function escapeAttr(text) {
    return String(text ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

let searchTimer = null;
el('searchInput').oninput = (event) => {
    const value = event.target.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
        state.query = value;
        loadFiles(true);
    }, 300);
};

el('btnClearFilter').onclick = () => {
    state.tag = '';
    state.query = '';
    el('searchInput').value = '';
    loadFiles(true);
};

el('btnNewFolder').onclick = createFolder;
el('btnRefresh').onclick = loadAll;
el('btnDeleteFolder').onclick = deleteCurrentFolder;

/* ------------------------------------------------------------------ */
/* сайдбар: на телефоне выдвижной                                    */
/* ------------------------------------------------------------------ */

function openSidebar() {
    el('sidebar').classList.add('open');
    el('scrim').classList.remove('hidden');
}

function closeSidebar() {
    el('sidebar').classList.remove('open');
    el('scrim').classList.add('hidden');
}

el('btnMenu').onclick = () => {
    if (el('sidebar').classList.contains('open')) closeSidebar();
    else openSidebar();
};
el('scrim').onclick = closeSidebar;

/* ------------------------------------------------------------------ */
/* запуск: без initData приложение бесполезно                          */
/* ------------------------------------------------------------------ */

function showGate(title, text, icon = '🔒') {
    el('gateIcon').textContent = icon;
    el('gateTitle').textContent = title;
    el('gateText').textContent = text;
    el('gate').classList.remove('hidden');
    el('emptyState').classList.add('hidden');
    el('filesGrid').classList.add('hidden');
}

if (!window.Telegram) {
    showGate(
        'Не загрузился Telegram SDK',
        'Скрипт telegram.org/js/telegram-web-app.js не загрузился — вероятно, сеть или блокировщик режет запрос. Если страница открыта в браузере, это ожидаемо: приложение работает только внутри Telegram.',
        '📡',
    );
} else if (!tg || !tg.initData) {
    showGate(
        'Страница открыта вне Telegram',
        'Telegram не передал данные авторизации (initData). Откройте бота и нажмите кнопку «TCloud» слева от поля ввода — по прямой ссылке в браузере приложение не работает.',
    );
} else {
    loadAll();
}
