// CityBus Chatbot - Intelligent Assistant for Bus Tracking
class CityBusChatbot {
    constructor() {
        this.isOpen = false;
        this.conversationHistory = [];
        this.currentContext = null;
        this.init();
    }

    init() {
        this.createChatbotElements();
        this.setupEventListeners();
        this.showWelcomeMessage();
        this.loadConversationHistory();
    }

    createChatbotElements() {
        // Elements are already in HTML, just initialize them
        this.toggleBtn = document.getElementById('chatbot-toggle');
        this.container = document.getElementById('chatbot-container');
        this.messagesContainer = document.getElementById('chatbot-messages');
        this.input = document.getElementById('chatbot-input');
        this.sendBtn = document.getElementById('chatbot-send');
        this.closeBtn = document.getElementById('chatbot-close');
        this.quickActions = document.getElementById('quick-actions');
    }

    setupEventListeners() {
        // Toggle chatbot
        this.toggleBtn.addEventListener('click', () => this.toggleChatbot());
        this.closeBtn.addEventListener('click', () => this.closeChatbot());

        // Send message on button click
        this.sendBtn.addEventListener('click', () => this.sendMessage());

        // Send message on Enter key
        this.input.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') {
                this.sendMessage();
            }
        });

        // Quick action buttons
        document.querySelectorAll('.quick-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const action = e.currentTarget.getAttribute('data-action');
                this.handleQuickAction(action);
            });
        });

        // Close chatbot when clicking outside
        document.addEventListener('click', (e) => {
            if (this.isOpen && !this.container.contains(e.target) && !this.toggleBtn.contains(e.target)) {
                this.closeChatbot();
            }
        });

        // Input focus effects
        this.input.addEventListener('focus', () => {
            this.container.classList.add('input-focused');
        });

        this.input.addEventListener('blur', () => {
            this.container.classList.remove('input-focused');
        });
    }

    toggleChatbot() {
        this.isOpen = !this.isOpen;
        if (this.isOpen) {
            this.openChatbot();
        } else {
            this.closeChatbot();
        }
    }

    openChatbot() {
        this.isOpen = true;
        this.container.style.display = 'flex';
        this.container.classList.add('open');
        this.toggleBtn.classList.add('active');

        // Focus input after animation
        setTimeout(() => {
            this.input.focus();
            this.scrollToBottom();
        }, 300);

    }

    closeChatbot() {
        this.container.classList.remove('open');
        this.toggleBtn.classList.remove('active');

        setTimeout(() => {
            if (!this.isOpen) this.container.style.display = 'none';
        }, 300);
        this.isOpen = false;
    }

    showWelcomeMessage() {
        const welcomeMessage = {
            type: 'bot',
            content: 'Which bus or stop are you looking for? You can also ask about routes and timetables.',
            timestamp: new Date()
        };

        this.addMessage(welcomeMessage);
    }

    async sendMessage() {
        const message = this.input.value.trim();
        if (!message) return;

        // Add user message
        this.addMessage({
            type: 'user',
            content: message,
            timestamp: new Date()
        });

        // Clear input
        this.input.value = '';

        // Show typing indicator
        this.showTypingIndicator();

        // Process message and get response
        try {
            const response = await this.processMessage(message);

            // Remove typing indicator
            this.hideTypingIndicator();

            // Add bot response
            setTimeout(() => {
                this.addMessage({
                    type: 'bot',
                    content: response,
                    timestamp: new Date()
                });
            }, 500);

        } catch (error) {
            this.hideTypingIndicator();
            this.addMessage({
                type: 'bot',
                content: "I apologize, but I'm having trouble processing your request. Please try again.",
                timestamp: new Date()
            });
        }
    }

    showTypingIndicator() {
        const typingDiv = document.createElement('div');
        typingDiv.className = 'message bot-message typing-indicator';
        typingDiv.innerHTML = `
            <div class="message-content">
                <div class="typing-dots">
                    <span></span>
                    <span></span>
                    <span></span>
                </div>
            </div>
        `;
        this.messagesContainer.appendChild(typingDiv);
        this.scrollToBottom();
    }

    hideTypingIndicator() {
        const typingIndicator = this.messagesContainer.querySelector('.typing-indicator');
        if (typingIndicator) {
            typingIndicator.remove();
        }
    }

    async processMessage(message) {
        // Convert to lowercase for easier matching
        const lowerMessage = message.toLowerCase();

        // Save to conversation history
        this.conversationHistory.push({ role: 'user', content: message });

        // Analyze intent and generate response
        const response = await this.analyzeIntent(lowerMessage);

        // Save bot response to history
        this.conversationHistory.push({ role: 'assistant', content: response });

        // Save to localStorage
        this.saveConversationHistory();

        return response;
    }

    async analyzeIntent(message) {
        const routes = Object.values(await loadBusRoutes()).filter(route => route.active);
        if (!routes.length) return 'No active routes are available right now.';
        const bus = message.match(/\bbus[\s-]*(\d+)\b/);
        if (bus) {
            const fleet = await apiGet('/api/v1/buses?size=100');
            const vehicle = fleet.content.find(b => b.code.toLowerCase() === `bus-${bus[1]}`);
            if (!vehicle) return 'I could not find that bus in the fleet.';
            const route = routes.find(r => r.number === vehicle.routeNumber);
            if (!route) return 'That bus has no active route.';
            const label = `**${vehicle.code.toUpperCase()}** on Route ${route.number} - ${route.name}`;
            if (!vehicle.live?.visible || !vehicle.live.coords) return `${label}\nLive GPS is currently off.`;
            const nearest = route.stops.map(stop => ({
                name: stop.name, km: haversineKm(...vehicle.live.coords, ...stop.coords)
            })).sort((a, b) => a.km - b.km)[0];
            return `${label}\nNearest stop to its last position is ${nearest.name} (${nearest.km.toFixed(1)} km away).`;
        }
        const number = message.match(/\broute\s*(\d+)\b/)?.[1];
        const schedule = /\b(schedule|time|when|timetable|first|last)\b/.test(message);
        const query = message.replace(/\b(bus|stop|station|route|which|at|near|from|to|where|is|the|for|schedule)\b/g, ' ').trim();
        const matches = routes.filter(route => route.stops.some(({name}) =>
            message.includes(name.toLowerCase()) || (query.length >= 3 && name.toLowerCase().includes(query))));
        const selected = number ? routes.filter(r => r.number === Number(number)) : matches;
        if (number && !selected.length) return 'That route is unavailable. Ask for all routes to see active services.';
        const list = selected.length ? selected : routes;
        const title = r => `**Route ${r.number}** - ${r.name}`;
        if (schedule) return list.map(r =>
            `${title(r)}\n${formatTime12h(r.firstBus)} to ${formatTime12h(r.lastBus)}, every ${r.frequencyMinutes} minutes`
        ).join('\n\n');
        if (selected.length === 1) {
            const r = selected[0];
            return `${title(r)}\n${r.stops.length} stops\n${r.stops.map(s => s.name).join(' \u2192 ')}`;
        }
        if (selected.length || /\broutes?\b/.test(message)) {
            return list.map(r => `${title(r)} (${r.stops.length} stops)`).join('\n');
        }
        if (message.includes('track')) return 'Which bus? Try "Where is bus 1?"';
        return 'Ask about a stop, a route number, a bus location or the timetable.';
    }

    handleQuickAction(action) {
        this.input.value = this.getQuickActionPrompt(action);
        this.sendMessage();
    }

    getQuickActionPrompt(action) {
        const prompts = {
            'track-bus': "I want to track a bus",
            'find-route': "Show me route information",
            'schedule': "Check bus schedule"
        };
        return prompts[action];
    }

    addMessage(messageData) {
        const messageElement = document.createElement('div');
        messageElement.className = `message ${messageData.type}-message`;

        const timeString = messageData.timestamp.toLocaleTimeString([], {
            hour: '2-digit', minute: '2-digit'
        });

        messageElement.innerHTML = `
            <div class="message-content">
                <div class="message-text">${this.formatMessage(messageData.content)}</div>
                <div class="message-time">${timeString}</div>
            </div>
        `;

        this.messagesContainer.appendChild(messageElement);
        this.scrollToBottom();

        // Add to conversation history
        this.conversationHistory.push(messageData);
    }

    formatMessage(content) {
        // Convert line breaks and basic formatting
        return escapeHtml(content).replace(/\n/g, '<br>')
                     .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
                     .replace(/\*(.*?)\*/g, '<em>$1</em>');
    }

    scrollToBottom() {
        this.messagesContainer.scrollTop = this.messagesContainer.scrollHeight;
    }

    saveConversationHistory() {
        try {
            localStorage.setItem('citybus_chat_history', JSON.stringify(this.conversationHistory));
        } catch (e) {
            console.warn('Could not save chat history:', e);
        }
    }

    loadConversationHistory() {
        try {
            const saved = localStorage.getItem('citybus_chat_history');
            if (saved) {
                this.conversationHistory = JSON.parse(saved);

                // Only keep last 10 messages to avoid clutter
                if (this.conversationHistory.length > 10) {
                    this.conversationHistory = this.conversationHistory.slice(-10);
                }
            }
        } catch (e) {
            console.warn('Could not load chat history:', e);
        }
    }

}

// Initialize chatbot when DOM is loaded
document.addEventListener('DOMContentLoaded', () => {
    window.citybusChatbot = new CityBusChatbot();

    // Add chatbot to global functions for integration
    window.openChatbot = () => window.citybusChatbot.openChatbot();
    window.askChatbot = (question) => {
        window.citybusChatbot.openChatbot();
        setTimeout(() => {
            document.getElementById('chatbot-input').value = question;
            window.citybusChatbot.sendMessage();
        }, 500);
    };
});

// Export for module usage
if (typeof module !== 'undefined' && module.exports) {
    module.exports = CityBusChatbot;
}
