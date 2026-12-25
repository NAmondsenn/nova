package nova.phone.screen

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.net.http.SslError
import android.os.Bundle
import android.os.Message
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.window.OnBackInvokedDispatcher
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewCompat
import nova.phone.Account
import nova.phone.NovaApp
import kotlin.concurrent.thread

/** The page's address, as [pageAddress] has it, for the screen. */
private const val ADDRESS = "address"

/** How long the page is waited for before that is said, in milliseconds. It is shown all the same if it comes later. */
private const val PATIENCE = 10_000L

/** What opens the settings page at an [address] which [pageAddress] gave. */
fun settingsAt(context: Context, address: String): Intent =
    Intent(context, SettingsActivity::class.java).putExtra(ADDRESS, address)

/** Opens an address in the phone's browser, if it is one for it: it may have come from a page or from the brain. */
fun openOutside(from: Activity, address: String) {
    if (!forBrowser(address)) return
    try {
        from.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(address)).addCategory(Intent.CATEGORY_BROWSABLE))
    } catch (e: ActivityNotFoundException) {
        // A phone with no browser has nothing to open it with.
    }
}

/**
 * Nova's own settings page, in a window of the app's. Here it can add the phone, which it asks the brain
 * for and [PageBridge] hears of.
 *
 * Only pages of the brain's own are ever loaded, and only over https with a certificate which is right. All
 * else goes to the phone's browser or nowhere, as this window is trusted with the phone's password.
 */
class SettingsActivity : Activity() {
    private val app get() = application as NovaApp

    private lateinit var origin: String
    private lateinit var bridge: PageBridge
    private lateinit var page: WebView

    // What is over the page until it is there, with its words, and its button for once it can't be reached.
    private lateinit var cover: View
    private lateinit var said: TextView
    private lateinit var again: Button

    // Whether the last try has failed, as Android then shows a page of its own in this one's place.
    private var failed = false
    private val slow = Runnable { unreachable() }

    // The last tab the page has opened, which is never seen.
    private var tab: WebView? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        origin = intent.getStringExtra(ADDRESS).orEmpty()
        val host = origin.removePrefix("https://")
        if (pageAddress(host) != origin) {
            finish()
            return
        }
        bridge = PageBridge(origin, known = { app.switchboard.name }, refused = { app.switchboard.stranger },
            add = { name, password, done -> add(host, name, password, done) }, browse = { openOutside(this, it) })
        page = makePage()
        cover = makeCover()
        setContentView(FrameLayout(this).apply {
            addView(page)
            addView(cover)
            // The page keeps clear of the bars, the camera and the keyboard, and need know nothing of them.
            setOnApplyWindowInsetsListener { _, insets ->
                val taken = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                setPadding(taken.left, taken.top, taken.right, taken.bottom)
                WindowInsets.CONSUMED
            }
        })
        // Back through the page's own sections first, as in a browser.
        onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT) {
            if (cover.visibility == View.GONE && page.canGoBack()) page.goBack() else finish()
        }
        open()
    }

    private fun makePage() = WebView(this).apply {
        setBackgroundColor(Color.BLACK)
        settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            // Without this a tab the page opens would take its own place.
            setSupportMultipleWindows(true)
        }
        webViewClient = Inside()
        webChromeClient = Tabs()
        // Only a page at this origin is given window.novaPhone at all, and the bridge looks at each message as well.
        WebViewCompat.addWebMessageListener(this, "novaPhone", setOf(origin)) { _, message, from, mainFrame, reply ->
            val text = if (message.type == WebMessageCompat.TYPE_STRING) message.data else null
            bridge.take(text, from.toString(), mainFrame) { reply.postMessage(it) }
        }
    }

    private fun makeCover(): View {
        said = letters(this, "", 24f, PLAIN).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        again = goldButton(this, "Try again").apply { setOnClickListener { open() } }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.BLACK)
            // Or a finger would reach the page under it.
            isClickable = true
            addView(said)
            addView(again, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = px(28f) })
        }
    }

    override fun onStart() {
        super.onStart()
        page.onResume()
    }

    override fun onStop() {
        super.onStop()
        // The page asks Nova for nothing while it can't be seen.
        page.onPause()
    }

    override fun onDestroy() {
        super.onDestroy()
        if (!::page.isInitialized) return
        cover.removeCallbacks(slow)
        tab?.destroy()
        // It can't be destroyed while it is on the screen.
        (page.parent as ViewGroup).removeView(page)
        page.destroy()
    }

    /** Opens the page, for the first time or once more. */
    private fun open() {
        failed = false
        said.text = "Connecting"
        again.visibility = View.INVISIBLE
        covered(true)
        cover.postDelayed(slow, PATIENCE)
        page.loadUrl("$origin/")
    }

    private fun shown() {
        if (failed) return
        cover.removeCallbacks(slow)
        covered(false)
    }

    private fun fail() {
        failed = true
        unreachable()
    }

    private fun unreachable() {
        cover.removeCallbacks(slow)
        said.text = "Can’t reach Nova"
        again.visibility = View.VISIBLE
        covered(true)
    }

    private fun covered(yes: Boolean) {
        cover.visibility = if (yes) View.VISIBLE else View.GONE
        page.importantForAccessibility =
            if (yes) View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS else View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
    }

    /** Has the phone be this satellite, and tells [done] whether it could be saved. */
    private fun add(host: String, name: String, password: String, done: (Boolean) -> Unit) {
        thread(name = "add") {
            val kept = try {
                app.add(Account(host, name, password))
                true
            } catch (e: Exception) {
                // The page is only told that it didn't work, and the log no more than what kind of fault it was, as
                // the rest of what it says may be of the account.
                Log.w("Nova", "The phone's account couldn't be saved: ${e.javaClass.name}")
                false
            }
            runOnUiThread { if (!isDestroyed) done(kept) }
        }
    }

    /** The answer for whatever isn't to be loaded. */
    private fun nothing() = WebResourceResponse("text/plain", "utf-8", 403, "Not here", emptyMap(), "".byteInputStream())

    /** What the page's own window may go to, and what becomes of it. */
    private inner class Inside : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val address = request.url.toString()
            if (bridge.belongsInside(address)) return false
            if (request.isForMainFrame) openOutside(this@SettingsActivity, address)
            return true
        }

        // For what Android doesn't ask the above about, such as a form which is sent. On a thread of its own.
        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest) =
            if (request.isForMainFrame && !bridge.belongsInside(request.url.toString())) nothing() else null

        override fun onPageCommitVisible(view: WebView, url: String) = shown()

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) fail()
        }

        // Tailscale answers for the brain while that restarts. Any other refusal is the brain's own, which says why.
        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (request.isForMainFrame && response.statusCode >= 500) fail()
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            fail()
        }

        // It is another process, which Android may end for its memory. Unless that is heard here, it ends the app too.
        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            finish()
            return true
        }
    }

    /** Gives each tab the page opens a window which is never seen, only to hear where it is to go. */
    private inner class Tabs : WebChromeClient() {
        override fun onCreateWindow(view: WebView, isDialog: Boolean, isUserGesture: Boolean, resultMsg: Message): Boolean {
            tab?.destroy()
            tab = WebView(this@SettingsActivity).apply { webViewClient = Outside() }
            (resultMsg.obj as WebView.WebViewTransport).webView = tab
            resultMsg.sendToTarget()
            return true
        }
    }

    /** For such a tab: the phone's browser has it instead, and nothing is loaded here. */
    private inner class Outside : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            openOutside(this@SettingsActivity, request.url.toString())
            return true
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest) = nothing()

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail) = true
    }
}
