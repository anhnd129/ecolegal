document.addEventListener('DOMContentLoaded', () => {
    // 1. Elements
    const uploadZone = document.getElementById('uploadZone');
    const fileInput = document.getElementById('fileInput');
    const fileList = document.getElementById('fileList');
    const processBtn = document.getElementById('processBtn');

    // Loading State
    const loadingContainer = document.getElementById('loadingContainer');
    const loadingTitle = document.getElementById('loadingTitle');

    // Results
    const resultContainer = document.getElementById('resultContainer');
    const markdownContent = document.getElementById('markdownContent');
    const exportPdfBtn = document.getElementById('exportPdfBtn');

    // History Sidebar
    const historyList = document.getElementById('historyList');
    const emptyHistoryMsg = document.getElementById('emptyHistoryMsg');
    const clearHistoryBtn = document.getElementById('clearHistoryBtn');

    // Chat Sidebar
    const chatForm = document.getElementById('chatForm');
    const chatInput = document.getElementById('chatInput');
    const chatSubmitBtn = document.getElementById('chatSubmitBtn');
    const chatMessages = document.getElementById('chatMessages');

    let selectedFiles = [];
    let currentProjectContext = null;
    let currentHistoryId = null;   // ID của history item đang active
    let currentChatLog = [];       // [{text, isUser}] — chat session hiện tại

    // 2. History Storage Logic (LocalStorage)
    function loadHistory() {
        const history = JSON.parse(localStorage.getItem('ecolegal_history') || '[]');
        historyList.innerHTML = '';
        if (history.length === 0) {
            emptyHistoryMsg.classList.remove('hidden');
        } else {
            emptyHistoryMsg.classList.add('hidden');
            history.forEach(item => {
                const container = document.createElement('div');
                container.className = "relative group mb-2";

                const btn = document.createElement('button');
                btn.className = "w-full text-left p-3 rounded-xl bg-white/40 hover:bg-white/80 border border-transparent hover:border-sky-300 transition-all text-sm shadow-sm";
                const itemId = item.id || item.timestamp;
                btn.innerHTML = `<div class="pr-14"><span class="block font-bold text-slate-700 truncate" id="title-${itemId}">${item.filename}</span>
                                 <span class="block text-xs text-sky-600 mt-1 font-semibold">${new Date(item.timestamp).toLocaleString('vi-VN')}</span></div>`;
                btn.onclick = () => loadHistoryItem(item);

                // Nút đổi tên
                const editBtn = document.createElement('button');
                editBtn.innerHTML = '✎';
                editBtn.className = "absolute top-2 right-8 text-slate-400 hover:text-sky-600 p-1 opacity-0 group-hover:opacity-100 transition-opacity focus:outline-none text-lg";
                editBtn.title = "Đổi tên dự án";
                editBtn.onclick = (e) => {
                    e.stopPropagation();
                    const newName = prompt("Nhập tên gợi nhớ cho dự án này:", item.filename);
                    if (newName && newName.trim() !== '') {
                        item.filename = newName.trim();
                        const currentHistory = JSON.parse(localStorage.getItem('ecolegal_history') || '[]');
                        const index = currentHistory.findIndex(h => (h.id || h.timestamp) === itemId);
                        if (index > -1) {
                            currentHistory[index].filename = item.filename;
                            localStorage.setItem('ecolegal_history', JSON.stringify(currentHistory));
                            document.getElementById(`title-${itemId}`).textContent = item.filename;
                        }
                    }
                };

                // Nút xóa từng dự án
                const deleteBtn = document.createElement('button');
                deleteBtn.innerHTML = '×';
                deleteBtn.className = "absolute top-2 right-1 text-slate-400 hover:text-rose-600 p-1 opacity-0 group-hover:opacity-100 transition-opacity focus:outline-none text-xl font-bold leading-none";
                deleteBtn.title = "Xóa dự án này";
                deleteBtn.onclick = (e) => {
                    e.stopPropagation();
                    if (!confirm(`Xóa dự án "${item.filename}" khỏi lịch sử?`)) return;
                    const currentHistory = JSON.parse(localStorage.getItem('ecolegal_history') || '[]');
                    const filtered = currentHistory.filter(h => (h.id || h.timestamp) !== itemId);
                    localStorage.setItem('ecolegal_history', JSON.stringify(filtered));
                    // Nếu đang xem dự án này thì reset UI
                    if (currentHistoryId === itemId) {
                        resultContainer.classList.add('hidden');
                        uploadZone.classList.remove('hidden');
                        disableChat();
                    }
                    loadHistory();
                };

                container.appendChild(btn);
                container.appendChild(editBtn);
                container.appendChild(deleteBtn);
                historyList.appendChild(container);
            });
        }
    }

    function saveToHistory(filename, projectInfo, markdownResult) {
        const history = JSON.parse(localStorage.getItem('ecolegal_history') || '[]');
        const newId = Date.now();
        history.unshift({
            id: newId,
            timestamp: newId,
            filename: filename,
            projectInfo: projectInfo,
            markdownResult: markdownResult,
            chatLog: []   // Lịch sử chat sẽ được cập nhật dần
        });
        if (history.length > 20) history.pop();
        localStorage.setItem('ecolegal_history', JSON.stringify(history));
        loadHistory();
        return newId;
    }

    function updateHistoryChatLog(id, chatLog) {
        if (!id) return;
        const history = JSON.parse(localStorage.getItem('ecolegal_history') || '[]');
        const index = history.findIndex(h => (h.id || h.timestamp) === id);
        if (index > -1) {
            history[index].chatLog = chatLog;
            localStorage.setItem('ecolegal_history', JSON.stringify(history));
        }
    }

    function loadHistoryItem(item) {
        // Luôn đọc lại từ localStorage để lấy chatLog mới nhất
        // (item trong closure có thể là bản cũ trước khi chatLog được cập nhật)
        const itemId = item.id || item.timestamp;
        const allHistory = JSON.parse(localStorage.getItem('ecolegal_history') || '[]');
        const freshItem = allHistory.find(h => (h.id || h.timestamp) === itemId) || item;

        currentProjectContext = freshItem.projectInfo;
        currentHistoryId = itemId;
        currentChatLog = Array.isArray(freshItem.chatLog) ? [...freshItem.chatLog] : [];

        renderResult(freshItem.markdownResult);

        const hasChatLog = currentChatLog.length > 0;
        enableChat(hasChatLog
            ? `Báo cáo cũ đã được tải — khôi phục ${currentChatLog.filter(m => m.isUser).length} câu hỏi trước đó.`
            : "Báo cáo cũ đã được tải. Bạn có thể hỏi thêm về dự án này."
        );

        // Khôi phục lịch sử chat
        currentChatLog.forEach(msg => addMessage(msg.text, msg.isUser));
    }

    clearHistoryBtn.addEventListener('click', () => {
        if (confirm("Bạn có tin chắc muốn xóa toàn bộ lịch sử tra cứu trên máy tính này?")) {
            localStorage.removeItem('ecolegal_history');
            loadHistory();
            resultContainer.classList.add('hidden');
            uploadZone.classList.remove('hidden');
            disableChat();
        }
    });

    // 3. Upload & Drag-Drop Logic
    uploadZone.addEventListener('click', () => fileInput.click());

    uploadZone.addEventListener('dragover', (e) => {
        e.preventDefault();
        uploadZone.classList.add('border-sky-500', 'bg-sky-50/50');
    });

    uploadZone.addEventListener('dragleave', () => {
        uploadZone.classList.remove('border-sky-500', 'bg-sky-50/50');
    });

    uploadZone.addEventListener('drop', (e) => {
        e.preventDefault();
        uploadZone.classList.remove('border-sky-500', 'bg-sky-50/50');
        if (e.dataTransfer.files.length > 0) handleFiles(e.dataTransfer.files);
    });

    fileInput.addEventListener('change', (e) => {
        if (e.target.files.length > 0) handleFiles(e.target.files);
        // Reset file input predictability constraint
        fileInput.value = '';
    });

    function handleFiles(files) {
        const newFiles = Array.from(files);

        // Append only files that aren't already in the list
        newFiles.forEach(newFile => {
            if (!selectedFiles.find(f => f.name === newFile.name)) {
                selectedFiles.push(newFile);
            }
        });

        renderFileList();
    }

    function renderFileList() {
        fileList.innerHTML = '';
        selectedFiles.forEach((f, index) => {
            // Create a badge for the uploaded file
            const badge = document.createElement('span');
            badge.className = "px-3 py-1 bg-white border border-sky-300 text-sky-700 text-xs font-bold rounded-full shadow-sm flex items-center justify-between";
            badge.textContent = f.name;

            // Add a remove (x) button
            const removeBtn = document.createElement('button');
            removeBtn.innerHTML = '&times;';
            removeBtn.className = "text-rose-500 hover:text-rose-700 ml-2 font-black text-sm focus:outline-none";
            removeBtn.onclick = (e) => {
                e.stopPropagation(); // Avoid triggering the upload zone click
                selectedFiles.splice(index, 1);
                renderFileList(); // Re-render the list after deletion
            };

            badge.appendChild(removeBtn);
            fileList.appendChild(badge);
        });

        // Show or hide the submit button based on file count
        if (selectedFiles.length > 0) {
            processBtn.classList.remove('hidden');
            processBtn.disabled = false;
        } else {
            processBtn.classList.add('hidden');
            processBtn.disabled = true;
        }
    }

    // Error display helper
    const errorDisplay = document.getElementById('errorDisplay');
    function showError(htmlMessage) {
        errorDisplay.innerHTML = htmlMessage;
        errorDisplay.classList.remove('hidden');
        uploadZone.classList.remove('hidden');
        setTimeout(() => errorDisplay.classList.add('hidden'), 10000);
    }

    // 4. Primary API Request Call
    processBtn.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (selectedFiles.length === 0) return;

        errorDisplay.classList.add('hidden');
        uploadZone.classList.add('hidden');
        resultContainer.classList.add('hidden');
        loadingContainer.classList.remove('hidden');
        loadingContainer.classList.add('flex');
        loadingTitle.textContent = "Đang tải và đồng bộ tài liệu dự án...";
        disableChat();

        const formData = new FormData();
        selectedFiles.forEach(f => formData.append('files', f));
        const combinedFilename = selectedFiles.map(f => f.name).join(", ");

        try {
            const response = await fetch('/api/process', { method: 'POST', body: formData });

            // Artificial update message for better UX predictability
            loadingTitle.textContent = "Đang tra cứu pháp luật (có thể mất 1 phút)...";

            const data = await response.json();

            if (!response.ok) {
                if (data.error_code === 'SESSION_EXPIRED') {
                    showError(`⚠️ ${data.error} → <a href="/admin" class="underline font-bold">Vào trang Admin</a>`);
                } else if (data.error_code === 'SERVER_BUSY') {
                    showError(`⏳ ${data.error}`);
                } else {
                    showError(`❌ ${data.error || 'Lỗi không xác định từ máy chủ.'}`);
                }
                return;
            }

            if (data.result && data.project_info) {
                currentProjectContext = data.project_info;
                currentChatLog = [];
                renderResult(data.result);
                currentHistoryId = saveToHistory(combinedFilename, data.project_info, data.result);
                enableChat("Tra cứu thành công! Hệ thống sẵn sàng trích xuất thêm dữ liệu nếu bạn có yêu cầu.");
            }
        } catch (error) {
            showError(`❌ Lỗi kết nối: ${error.message}`);
        } finally {
            loadingContainer.classList.add('hidden');
            loadingContainer.classList.remove('flex');

            // Fully reset inputs post-process
            selectedFiles = [];
            fileList.innerHTML = '';
            processBtn.classList.add('hidden');
        }
    });

    // 5. Rendering Logic
    function renderResult(markdownText) {
        uploadZone.classList.add('hidden');
        resultContainer.classList.remove('hidden');

        // Strip NotebookLM citations
        const cleanText = markdownText.replace(/\[[0-9,\s-]+\]/g, '');

        // Render Markdown to DOM
        markdownContent.innerHTML = marked.parse(cleanText);
    }

    // 6. Follow-up Chat System
    const newSearchBtn = document.getElementById('newSearchBtn');
    if (newSearchBtn) {
        newSearchBtn.addEventListener('click', () => {
            // Reset state to initial upload UI
            resultContainer.classList.add('hidden');
            uploadZone.classList.remove('hidden');
            selectedFiles = [];
            fileList.innerHTML = '';
            processBtn.classList.add('hidden');
            disableChat();
        });
    }
    function enableChat(introMsg) {
        chatInput.disabled = false;
        chatSubmitBtn.disabled = false;
        chatInput.placeholder = "Ví dụ: Dự án này do cơ quan nào phê duyệt ĐTM?";
        chatMessages.innerHTML = `<div class="bg-indigo-50 border border-indigo-100 text-indigo-900 p-3 rounded-2xl rounded-tl-none text-sm self-start max-w-[90%] font-semibold shadow-sm">${introMsg}</div>`;
    }

    function disableChat() {
        chatInput.disabled = true;
        chatSubmitBtn.disabled = true;
        chatInput.placeholder = "Tính năng khóa khi chưa Upload dự án...";
        currentProjectContext = null;
        currentHistoryId = null;
        currentChatLog = [];
    }

    function addMessage(text, isUser = false) {
        const div = document.createElement('div');
        div.className = `p-3 rounded-2xl text-sm max-w-[90%] shadow-sm ${isUser ? 'bg-indigo-600 text-white font-medium rounded-tr-none self-end'
            : 'bg-white border border-slate-200 text-slate-800 rounded-tl-none self-start prose prose-sm prose-slate'
            }`;

        const cleanText = isUser ? text : text.replace(/\[[0-9,\s-]+\]/g, '');
        div.innerHTML = isUser ? cleanText : marked.parse(cleanText);
        chatMessages.appendChild(div);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    chatForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const msg = chatInput.value.trim();
        if (!msg || !currentProjectContext) return;

        addMessage(msg, true);
        chatInput.value = '';
        chatInput.disabled = true;
        chatSubmitBtn.disabled = true;

        const typingId = 'typing-' + Date.now();
        const typingDiv = document.createElement('div');
        typingDiv.id = typingId;
        typingDiv.className = `p-3 rounded-2xl bg-white border border-slate-200 text-slate-500 rounded-tl-none self-start shadow-sm text-sm font-medium animate-pulse`;
        typingDiv.innerHTML = "Đang suy nghĩ <span class='animate-bounce inline-block'>.</span><span class='animate-bounce inline-block delay-75'>.</span><span class='animate-bounce inline-block delay-150'>.</span>";
        chatMessages.appendChild(typingDiv);
        chatMessages.scrollTop = chatMessages.scrollHeight;

        try {
            const formData = new FormData();
            formData.append('project_info', currentProjectContext);
            formData.append('message', msg);

            const response = await fetch('/api/chat', { method: 'POST', body: formData });

            document.getElementById(typingId).remove();

            const data = await response.json();
            if (!response.ok) {
                if (data.error_code === 'SESSION_EXPIRED') {
                    addMessage(`⚠️ ${data.error} → <a href="/admin" class="underline font-bold">Vào trang Admin để cập nhật.</a>`, false);
                } else if (data.error_code === 'SERVER_BUSY') {
                    addMessage(`⏳ ${data.error}`, false);
                } else {
                    addMessage(`❌ ${data.error || 'Máy chủ từ chối kết nối.'}`, false);
                }
                return;
            }
            addMessage(data.result, false);

            // Lưu cặp hỏi-đáp vào lịch sử (chỉ khi thành công)
            currentChatLog.push({ text: msg, isUser: true });
            currentChatLog.push({ text: data.result, isUser: false });
            updateHistoryChatLog(currentHistoryId, currentChatLog);

        } catch (err) {
            document.getElementById(typingId)?.remove();
            addMessage(`❌ Lỗi kết nối: ${err.message}`, false);
        } finally {
            chatInput.disabled = false;
            chatSubmitBtn.disabled = false;
            chatInput.focus();
        }
    });

    // 7. Output Result Handling
    exportPdfBtn.addEventListener('click', () => {
        // Simple HTML5 solution for exact WYSIWYG printing
        window.print();
    });

    // Boot routines
    loadHistory();
    disableChat();
});
