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
    currentFolderId: null,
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
        notify('Ошибка авторизации. Перезапустите приложение.');
        throw new Error('Unauthorized');
    }
    if (!res.ok) {
        let message = `Ошибка ${res.status}`;
        try {
            const body = await res.json();
            if (body.error) message = body.error;
        } catch (_) { /* not json */ }
        throw new Error(message);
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
        const [foldersData, tagsData] = await Promise.all([
            api('/api/folders'),
            api('/api/tags'),
        ]);
        state.folders = foldersData.folders;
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
        div.className = `px-2 py-1.5 rounded-md cursor-pointer text-sm truncate transition ${
            active ? 'bg-blue-50 text-blue-700 font-medium' : 'hover:bg-gray-100 text-gray-700'
        }`;
        div.style.paddingLeft = `${8 + folder.depth * 14}px`;
        div.textContent = `📁 ${folder.name}`;
        div.onclick = () => {
            state.tag = '';
            state.currentFolderId = folder.id;
            loadFiles(true);
        };
        container.appendChild(div);
    });
}

function renderTags() {
    const container = el('tagsList');
    container.innerHTML = '';

    if (!state.tags.length) {
        container.innerHTML = '<p class="px-2 py-1 text-xs text-gray-400">Пока нет тегов</p>';
        return;
    }

    state.tags.forEach((tag) => {
        const active = state.tag.toLowerCase() === tag.name.toLowerCase();
        const div = document.createElement('div');
        div.className = `px-2 py-1.5 rounded-md cursor-pointer text-sm truncate transition ${
            active ? 'bg-blue-50 text-blue-700 font-medium' : 'hover:bg-gray-100 text-gray-700'
        }`;
        div.textContent = `#${tag.name} · ${tag.count}`;
        div.onclick = () => {
            state.tag = active ? '' : tag.name;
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
    card.className = 'bg-white rounded-xl overflow-hidden shadow-sm border border-gray-100 hover:shadow-md transition flex flex-col';

    const preview = document.createElement('div');
    preview.className = 'relative h-28 bg-gray-100 flex items-center justify-center cursor-pointer overflow-hidden';

    if (file.has_preview) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.alt = file.file_name;
        img.className = 'w-full h-full object-cover';
        img.src = `/api/files/${file.id}/thumb?w=320`;
        img.onerror = () => {
            img.remove();
            preview.innerHTML = `<span class="text-3xl">${iconFor(file)}</span>`;
        };
        img.onclick = () => openLightbox(img.src);
        preview.appendChild(img);
    } else {
        preview.innerHTML = `<span class="text-3xl">${iconFor(file)}</span>`;
    }

    if (file.status === 'broken') {
        const badge = document.createElement('span');
        badge.className = 'absolute top-1 right-1 px-1.5 py-0.5 bg-red-600 text-white text-[10px] rounded';
        badge.textContent = 'битый';
        preview.appendChild(badge);
    }

    if (file.tags.length) {
        const tagsRow = document.createElement('div');
        tagsRow.className = 'absolute bottom-1 left-1 flex flex-wrap gap-1';
        file.tags.slice(0, 2).forEach((tag) => {
            const chip = document.createElement('span');
            chip.className = 'px-1 py-0.5 bg-black/50 text-white text-[10px] rounded';
            chip.textContent = `#${tag}`;
            tagsRow.appendChild(chip);
        });
        preview.appendChild(tagsRow);
    }

    const body = document.createElement('div');
    body.className = 'p-2 flex-1 flex flex-col gap-1';

    const name = document.createElement('div');
    name.className = 'text-xs font-medium text-gray-800 truncate';
    name.title = file.file_name;
    name.textContent = file.file_name;

    const meta = document.createElement('div');
    meta.className = 'text-[11px] text-gray-500';
    meta.textContent = formatSize(file.file_size);

    const actions = document.createElement('div');
    actions.className = 'mt-1 flex gap-1';
    actions.innerHTML = `
        <button data-action="send" class="flex-1 px-2 py-1 bg-blue-600 text-white rounded text-[11px] font-medium hover:bg-blue-700 transition">Отправить</button>
        <button data-action="more" class="px-2 py-1 bg-gray-100 text-gray-700 rounded text-[11px] font-medium hover:bg-gray-200 transition">⋯</button>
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
        `<p class="text-sm font-medium text-gray-800 truncate">${escapeHtml(file.file_name)}</p>
         <p class="text-xs text-gray-500 mb-3">${formatSize(file.file_size)} · проверено: ${file.last_checked_at ? formatDate(file.last_checked_at) : 'никогда'}</p>
         <div class="space-y-1">
            ${actions.map(([label], i) => `
                <button data-i="${i}" class="w-full text-left px-3 py-2 rounded-md text-sm hover:bg-gray-100 transition ${
                    label === 'Удалить' ? 'text-red-600' : 'text-gray-700'
                }">${label}</button>`).join('')}
         </div>
         <button data-close class="mt-3 w-full px-3 py-2 bg-gray-100 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-200 transition">Отмена</button>`,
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
        `<p class="text-sm font-medium text-gray-800 mb-3">Переименовать</p>
         <input id="renameInput" value="${escapeAttr(base)}" class="w-full px-3 py-2 border border-gray-200 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
         <div class="mt-3 flex gap-2">
            <button id="renameCancel" class="flex-1 px-3 py-2 bg-gray-100 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-200 transition">Отмена</button>
            <button id="renameOk" class="flex-1 px-3 py-2 bg-blue-600 text-white rounded-md text-sm font-medium hover:bg-blue-700 transition">Сохранить</button>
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
        <span class="inline-flex items-center gap-1 px-2 py-1 bg-blue-50 text-blue-700 rounded text-xs">
            #${escapeHtml(tag)}
            <button data-remove="${i}" class="text-blue-400 hover:text-blue-700 leading-none">&times;</button>
        </span>`).join('');

    openModal(
        `<p class="text-sm font-medium text-gray-800 mb-1">Теги</p>
         <p class="text-xs text-gray-500 mb-3">Максимум 10, Enter — добавить</p>
         <div id="tagChips" class="flex flex-wrap gap-1.5 mb-2"></div>
         <input id="tagInput" placeholder="новый тег" class="w-full px-3 py-2 border border-gray-200 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
         <div id="tagSuggestions" class="mt-2 flex flex-wrap gap-1.5"></div>
         <div class="mt-3 flex gap-2">
            <button id="tagCancel" class="flex-1 px-3 py-2 bg-gray-100 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-200 transition">Отмена</button>
            <button id="tagOk" class="flex-1 px-3 py-2 bg-blue-600 text-white rounded-md text-sm font-medium hover:bg-blue-700 transition">Сохранить</button>
         </div>`,
        (root) => {
            const input = root.querySelector('#tagInput');
            const chipsBox = root.querySelector('#tagChips');
            const suggestions = root.querySelector('#tagSuggestions');

            const paint = () => {
                chipsBox.innerHTML = chips(current) || '<span class="text-xs text-gray-400">без тегов</span>';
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
                    .map((name) => `<button data-suggest="${escapeAttr(name)}" class="px-2 py-0.5 bg-gray-100 text-gray-600 rounded text-xs hover:bg-gray-200 transition">#${escapeHtml(name)}</button>`)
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
            root.querySelector('#tagCancel').onclick = closeModal;
            root.querySelector('#tagOk').onclick = async () => {
                closeModal();
                try {
                    const data = await api('/api/files/tags', {
                        method: 'POST',
                        body: JSON.stringify({ file_id: file.id, tags: current }),
                    });
                    file.tags = data.tags;
                    await loadAll();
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
        `<p class="text-sm font-medium text-gray-800 mb-3">Переместить в папку</p>
         <div class="space-y-0.5 max-h-64 overflow-y-auto">
            ${options.map((folder) => `
                <button data-folder="${folder.id}" style="padding-left:${8 + folder.depth * 14}px"
                        class="w-full text-left px-2 py-2 rounded-md text-sm text-gray-700 hover:bg-gray-100 transition truncate">
                    📁 ${escapeHtml(folder.name)}
                </button>`).join('')}
         </div>
         <button data-close class="mt-3 w-full px-3 py-2 bg-gray-100 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-200 transition">Отмена</button>`,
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
        `<p class="text-sm font-medium text-gray-800 mb-1">Удалить файл?</p>
         <p class="text-xs text-gray-500 mb-3 truncate">${escapeHtml(file.file_name)}</p>
         <p class="text-xs text-gray-500 mb-3">Запись исчезнет из каталога. Сообщение в Telegram может остаться — это каталог, а не хранилище.</p>
         <div class="flex gap-2">
            <button id="delCancel" class="flex-1 px-3 py-2 bg-gray-100 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-200 transition">Отмена</button>
            <button id="delOk" class="flex-1 px-3 py-2 bg-red-600 text-white rounded-md text-sm font-medium hover:bg-red-700 transition">Удалить</button>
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

function createFolder() {
    openModal(
        `<p class="text-sm font-medium text-gray-800 mb-3">Новая папка</p>
         <input id="folderInput" placeholder="Название" class="w-full px-3 py-2 border border-gray-200 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
         <div class="mt-3 flex gap-2">
            <button id="folderCancel" class="flex-1 px-3 py-2 bg-gray-100 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-200 transition">Отмена</button>
            <button id="folderOk" class="flex-1 px-3 py-2 bg-blue-600 text-white rounded-md text-sm font-medium hover:bg-blue-700 transition">Создать</button>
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

loadAll();
