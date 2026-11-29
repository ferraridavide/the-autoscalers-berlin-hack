import { useState } from 'react'
import { AlertCircle, BellPlus, MessageCircle, X } from 'lucide-react'
import type { ChatAttachment } from '../api'
import { ChatThread } from './ChatThread'
import { ImageLightbox } from './ImageLightbox'
import { IncomingNotificationToast } from './IncomingNotificationToast'
import { PhoneOnboarding } from './PhoneOnboarding'
import { ThreadList } from './ThreadList'
import { useMessagingSession } from './useMessagingSession'

export function MessagingPage() {
  const {
    apiMode,
    switchApiMode,
    session,
    isRegistering,
    connectionStatus,
    threads,
    activeThread,
    activeThreadId,
    activeMessages,
    activeTyping,
    loadingMessages,
    autoPlayVoice,
    toasts,
    errorBanner,
    clearError,
    demoCases,
    loadingDemoCases,
    loginWithPhone,
    loginWithDemoCase,
    logout,
    selectThread,
    uploadMedia,
    uploadHomeTourVideo,
    sendMessage,
    setTyping,
    isStartingAudit,
    triggerDemoAudit,
    resetMockDemo,
    dismissToast,
  } = useMessagingSession()

  const [lightbox, setLightbox] = useState<{
    attachment: ChatAttachment
    senderName: string
  } | null>(null)

  if (!session) {
    return (
      <PhoneOnboarding
        apiMode={apiMode}
        isRegistering={isRegistering}
        error={errorBanner}
        demoCases={demoCases}
        loadingDemoCases={loadingDemoCases}
        onSwitchApiMode={switchApiMode}
        onSubmit={loginWithPhone}
        onSelectDemoCase={loginWithDemoCase}
      />
    )
  }

  return (
    <div className="h-screen w-screen overflow-hidden bg-[#d1d7db] md:p-4 flex flex-col">
      {/* Incoming WebSocket push notifications */}
      <IncomingNotificationToast
        toasts={toasts}
        onOpenThread={(threadId) => selectThread(threadId)}
        onDismiss={dismissToast}
      />

      {/* Fullscreen image viewer */}
      <ImageLightbox
        attachment={lightbox?.attachment ?? null}
        senderName={lightbox?.senderName}
        onClose={() => setLightbox(null)}
      />

      {/* Error banner */}
      {errorBanner && (
        <div className="max-w-6xl w-full mx-auto mb-2 rounded-xl bg-rose-600 text-white px-4 py-2 text-xs font-medium flex items-center justify-between gap-3 shadow-md">
          <span className="inline-flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            {errorBanner}
          </span>
          <button
            type="button"
            onClick={clearError}
            className="rounded-full p-0.5 hover:bg-white/20 cursor-pointer"
            aria-label="Dismiss error"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Main two-column WhatsApp Web shell (single-pane stacked on mobile) */}
      <div className="flex-1 min-h-0 max-w-6xl w-full mx-auto bg-white md:rounded-2xl md:shadow-2xl md:border md:border-slate-300/70 overflow-hidden flex">
        {/* Left pane: Thread Inbox */}
        <div
          className={`w-full md:w-[340px] lg:w-[370px] shrink-0 h-full ${
            activeThread ? 'hidden md:block' : 'block'
          }`}
        >
          <ThreadList
            apiMode={apiMode}
            phoneNumber={session.phoneNumber}
            displayName={session.displayName}
            connectionStatus={connectionStatus}
            threads={threads}
            activeThreadId={activeThreadId}
            onSelectThread={(id) => selectThread(id)}
            onSwitchApiMode={switchApiMode}
            onLogout={logout}
            isStartingAudit={isStartingAudit}
            onTriggerDemoAudit={() => void triggerDemoAudit()}
            onResetMockDemo={resetMockDemo}
          />
        </div>

        {/* Right pane: Active Chat or Desktop Empty State */}
        <div className={`flex-1 min-w-0 h-full ${activeThread ? 'block' : 'hidden md:block'}`}>
          {activeThread ? (
            <ChatThread
              thread={activeThread}
              messages={activeMessages}
              loading={loadingMessages}
              agentTyping={activeTyping}
              autoPlayVoice={autoPlayVoice}
              onBack={() => selectThread(null)}
              onUploadMedia={uploadMedia}
              onUploadHomeTourVideo={uploadHomeTourVideo}
              onSendMessage={sendMessage}
              onTypingChange={setTyping}
              onOpenLightbox={(attachment, senderName) => setLightbox({ attachment, senderName })}
            />
          ) : (
            <div className="h-full bg-[#f0f2f5] flex flex-col items-center justify-center p-8 text-center">
              <div className="max-w-sm space-y-4">
                <div className="w-20 h-20 rounded-full bg-emerald-100 text-[#00a884] mx-auto flex items-center justify-center shadow-inner">
                  <MessageCircle className="w-10 h-10" />
                </div>
                <div className="space-y-1.5">
                  <h2 className="text-xl font-bold text-slate-800">SiteCheck Messenger</h2>
                  <p className="text-sm text-slate-600 leading-relaxed">
                    Connected as{' '}
                    <span className="font-mono font-semibold text-slate-800">
                      {session.phoneNumber}
                    </span>
                    . Select a conversation on the left, or start a live site check to receive
                    voice instructions and photo prompts.
                  </p>
                </div>
                <button
                  type="button"
                  disabled={isStartingAudit}
                  onClick={() => void triggerDemoAudit()}
                  className="inline-flex items-center gap-2 rounded-full bg-[#00a884] hover:bg-[#008f70] disabled:opacity-60 text-white text-sm font-semibold px-5 py-2.5 shadow-sm transition-colors cursor-pointer"
                >
                  <BellPlus className="w-4 h-4" />
                  {isStartingAudit
                    ? 'Starting audit…'
                    : apiMode === 'live'
                      ? 'Start live demo audit'
                      : 'Simulate incoming audit'}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
