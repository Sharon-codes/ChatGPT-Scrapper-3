// background.js — service worker queue + retry for backend ingest

console.log("Service worker active");

// const INGEST_URL = "http://localhost:8000/api/ingest";
// EVENT_LOG_URL = "http://localhost:8000/api/event-log"
const INGEST_URL =
  "https://aunpbdtpdp.us-west-2.awsapprunner.com/api/ingest";
const EVENT_LOG_URL = "https://aunpbdtpdp.us-west-2.awsapprunner.com/api/event-log";

// URL validation helper
function isValidUrl(string) {
  try {
    new URL(string);
    return true;
  } catch (_) {
    return false;
  }
}

// Validate URLs on startup
if (!isValidUrl(INGEST_URL)) {
  console.error("Invalid INGEST_URL:", INGEST_URL);
}
if (!isValidUrl(EVENT_LOG_URL)) {
  console.error("Invalid EVENT_LOG_URL:", EVENT_LOG_URL);
}

const QUEUE_KEY = 'ingest_queue';
const MAX_RETRIES = 2;
const RETRY_DELAY = 2000;

// Fallback in-memory queue if storage is unavailable (e.g., "No SW")
let memoryQueue = [];

function storageAvailable() {
  return typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local;
}

// Keep SW alive periodically
try {
  if (chrome.alarms) {
    chrome.alarms.create('keepalive', { periodInMinutes: 1 });
    chrome.alarms.onAlarm.addListener((a) => {
      if (a && a.name === 'keepalive') {
        console.log('keepalive');
      }
    });
  }
} catch (_) {}

// Listen for messages from content script
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  console.log("Background received message:", message);
  
  if (message.type === 'QUEUE_INGEST') {
    console.log("Queueing ingest payload:", message.payload);
    queueIngest(message.payload);
    sendResponse && sendResponse({ status: 'queued' });
  } else if (message.type === 'PING') {
    console.log("Ping received from:", sender.tab?.url);
    sendResponse && sendResponse({ status: 'pong', timestamp: Date.now() });
  } else if (message.type === 'SAVE_EVENT_LOG') {
    saveEventLog(message.payload).then((ok) => {
      sendResponse && sendResponse({ ok });
    });
    return true; // keep message channel open for async response
  }
});

async function saveEventLog(payload) {
  try {
    // Validate URL before making request
    if (!isValidUrl(EVENT_LOG_URL)) {
      console.error("Invalid EVENT_LOG_URL:", EVENT_LOG_URL);
      return false;
    }

    const res = await fetch(EVENT_LOG_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      // Add timeout to prevent hanging requests
      signal: AbortSignal.timeout ? AbortSignal.timeout(30000) : undefined, // 30 second timeout (fallback for older browsers)
    });

    if (!res.ok) {
      console.warn("Event log save failed", res.status, await res.text());
      return false;
    }
    console.log("Event log saved");
    return true;
  } catch (e) {
    // Provide more detailed error information
    if (e.name === "AbortError") {
      console.error("Event log save timeout:", e);
    } else if (
      e.name === "TypeError" &&
      e.message.includes("Failed to fetch")
    ) {
      console.error("Network error saving event log:", {
        error: e.message,
        url: EVENT_LOG_URL,
        possibleCauses: [
          "Network connectivity issues",
          "Server is down or unreachable",
          "Invalid URL format",
          "CORS restrictions",
          "Extension permissions issue",
        ],
      });
    } else {
      console.error("Event log error", e);
    }
    return false;
  }
}

function payloadHash(p) {
  try {
    // Include user_prompt_text in hash for better deduplication
    const hashContent = [
      p.conversation_id || "",
      (p.raw_chatgpt_text || "").trim(),
      (p.user_prompt_text || "").trim()
    ].join("|");
    
    return btoa(
      unescape(encodeURIComponent(hashContent))
    ).slice(0, 120);
  } catch (_) {
    return String(Date.now());
  }
}

async function queueIngest(payload) {
  try {
    const queue = await getQueue();
    const ph = payloadHash(payload);
    
    // Check for duplicates by hash
    const exists = queue.some((q) => q.hash === ph);
    if (exists) {
      console.log("Duplicate payload suppressed (hash match):", ph.slice(0, 20) + "...");
      return;
    }
    
    // Additional duplicate check: same conversation + similar content within last 30 seconds
    const now = Date.now();
    const recentDuplicate = queue.find(q => 
      q.payload.conversation_id === payload.conversation_id &&
      (now - q.timestamp) < 30000 && // within 30 seconds
      q.payload.raw_chatgpt_text === payload.raw_chatgpt_text
    );
    
    if (recentDuplicate) {
      console.log("Duplicate payload suppressed (recent similar content)");
      return;
    }
    
    queue.push({ payload, retries: 0, timestamp: now, hash: ph });
    await saveQueue(queue);
    console.log("Payload queued, queue length:", queue.length, "hash:", ph.slice(0, 20) + "...");
    processQueue();
  } catch (error) {
    console.error("Error queueing payload:", error);
  }
}

async function getQueue() {
  try {
    if (!storageAvailable()) {
      console.warn("Storage not available, using in-memory queue");
      return memoryQueue;
    }
    const result = await chrome.storage.local.get(QUEUE_KEY);
    return result[QUEUE_KEY] || [];
  } catch (error) {
    console.error("Error getting queue:", error);
    return memoryQueue;
  }
}

async function saveQueue(queue) {
  try {
    if (!storageAvailable()) {
      memoryQueue = queue;
      return;
    }
    await chrome.storage.local.set({ [QUEUE_KEY]: queue });
  } catch (error) {
    console.error("Error saving queue:", error);
    memoryQueue = queue;
  }
}

async function processQueue() {
  const queue = await getQueue();
  if (queue.length === 0) return;

  console.log("Processing queue, items:", queue.length);

  let queueModified = false;
  const itemsToRemove = [];

  for (const item of [...queue]) {
    if (item.retries >= MAX_RETRIES) {
      console.log(
        "Max retries reached for item, removing from queue:",
        item.hash
      );
      itemsToRemove.push(item);
      queueModified = true;
      continue;
    }

    try {
      // Validate URL before making request
      if (!isValidUrl(INGEST_URL)) {
        console.error("Invalid INGEST_URL, skipping request:", INGEST_URL);
        item.retries++;
        queueModified = true;
        continue;
      }

      console.log("Attempting to send payload to backend:", item.payload);
      console.log("Sending to URL:", INGEST_URL);

      const response = await fetch(INGEST_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(item.payload),
        // Add timeout to prevent hanging requests
        signal: AbortSignal.timeout ? AbortSignal.timeout(30000) : undefined, // 30 second timeout (fallback for older browsers)
      });

      console.log("Backend response status:", response.status);

      if (response.ok) {
        const responseText = await response.text();
        console.log("Payload sent successfully, response:", responseText);
        itemsToRemove.push(item);
        queueModified = true;
      } else {
        const errorText = await response.text();
        console.log(
          "Backend error, will retry:",
          response.status,
          response.statusText,
          errorText
        );
        item.retries++;
        queueModified = true;
      }
    } catch (error) {
      // Provide more detailed error information
      if (error.name === "AbortError") {
        console.error("Request timeout while sending payload:", error);
      } else if (
        error.name === "TypeError" &&
        error.message.includes("Failed to fetch")
      ) {
        console.error("Network error - Failed to fetch. Possible causes:", {
          error: error.message,
          url: INGEST_URL,
          possibleCauses: [
            "Network connectivity issues",
            "Server is down or unreachable",
            "Invalid URL format",
            "CORS restrictions",
            "Extension permissions issue",
          ],
        });
      } else {
        console.error("Unexpected error sending payload:", error);
      }
      item.retries++;
      queueModified = true;
    }
  }

  // Update queue if any changes were made
  if (queueModified) {
    const updatedQueue = queue.filter((item) => !itemsToRemove.includes(item));
    await saveQueue(updatedQueue);
    console.log(
      "Queue updated, removed",
      itemsToRemove.length,
      "items, remaining:",
      updatedQueue.length
    );
  }

  // Schedule next processing
  setTimeout(processQueue, RETRY_DELAY);
}

// Initialize persistent queue key if storage is available
(async () => {
  try {
    if (storageAvailable()) {
      const res = await chrome.storage.local.get(QUEUE_KEY);
      if (!res[QUEUE_KEY]) await chrome.storage.local.set({ [QUEUE_KEY]: [] });
    }
  } catch (_) {}
  processQueue();
  setInterval(processQueue, 3000); // Process more frequently for lower latency
})();
