package live.zerofive.tablet

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap

/** Two web views. Ours holds the tablet's screens (assets/) and may use the network through Net. The other one is for a program's own
 *  screen, under our tabs, and can't reach anything of ours. */
class MainActivity : Activity() {
    private lateinit var net: Net
    private lateinit var ours: WebView
    private lateinit var theirs: WebView
    private var theirHost = ""
    private val waiting = ConcurrentHashMap<String, String>()  // the newest line of each feed the screen hasn't had yet

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        net = Net(applicationContext)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        build()
        if (Build.VERSION.SDK_INT >= 33) onBackInvokedDispatcher.registerOnBackInvokedCallback(0) { js("back()") }
    }

    @Deprecated("Android 12 and before")
    override fun onBackPressed() = js("back()")

    override fun onWindowFocusChanged(has: Boolean) {
        super.onWindowFocusChanged(has)
        if (has) fullScreen()
    }

    override fun onResume() {
        super.onResume()
        js("window.woke && woke()")
    }

    override fun onDestroy() {
        ours.destroy()
        theirs.destroy()
        net.stop()
        super.onDestroy()
    }

    private fun fullScreen() {
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.run {
                hide(WindowInsets.Type.systemBars())
                systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_FULLSCREEN or
                View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
                View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun web() = WebView(this).apply {
        setBackgroundColor(Color.rgb(14, 15, 18))
        overScrollMode = View.OVER_SCROLL_NEVER
        settings.run {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            textZoom = 100  // the tablet's own text size would push the faders off the screen
        }
        webChromeClient = WebChromeClient()  // for a program's own "are you sure?"
    }

    private fun build() {
        ours = web().apply {
            settings.useWideViewPort = true  // drawn 1280 wide, whatever the tablet is
            settings.loadWithOverviewMode = true
            isLongClickable = false
            setOnLongClickListener { true }
            webViewClient = Ours()
            addJavascriptInterface(Bridge(), "Tablet")
        }
        theirs = web().apply {
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            visibility = View.GONE
            webViewClient = Theirs()
        }
        setContentView(FrameLayout(this).apply {
            setBackgroundColor(Color.rgb(14, 15, 18))
            addView(ours)
            addView(theirs)
        })
        ours.loadUrl(HOME + "index.html")
    }

    private fun js(code: String) = runOnUiThread { if (!isDestroyed) ours.evaluateJavascript(code, null) }

    private inner class Ours : WebViewClient() {
        /** Our own files, and nothing from anywhere else. */
        override fun shouldInterceptRequest(view: WebView, q: WebResourceRequest): WebResourceResponse {
            val name = q.url.path?.trimStart('/').orEmpty()
            val type = mapOf("html" to "text/html", "css" to "text/css", "js" to "text/javascript", "woff2" to "font/woff2")[name.substringAfterLast('.')]
            if (q.url.toString().startsWith(HOME) && type != null) try {
                return WebResourceResponse(type, if (type == "font/woff2") null else "utf-8", assets.open(name))
            } catch (_: IOException) { /* not one of ours */ }
            return WebResourceResponse("text/plain", "utf-8", 404, "Not here", emptyMap(), ByteArrayInputStream(ByteArray(0)))
        }

        override fun shouldOverrideUrlLoading(view: WebView, q: WebResourceRequest) = true
        override fun onRenderProcessGone(view: WebView, why: RenderProcessGoneDetail): Boolean { recreate(); return true }
    }

    private inner class Theirs : WebViewClient() {
        /** As wide as ours, however big the tablet's own setting makes things, so what's drawn for a laptop fits. */
        override fun onPageFinished(view: WebView, url: String) =
            view.evaluateJavascript("{ const m = document.querySelector('meta[name=viewport]'); const s = screen.width / 1280; if (m) m.content = `width=1280,initial-scale=${'$'}{s},minimum-scale=${'$'}{s},maximum-scale=${'$'}{s}` }", null)

        override fun shouldOverrideUrlLoading(view: WebView, q: WebResourceRequest) = q.url.authority != theirHost
        override fun onRenderProcessGone(view: WebView, why: RenderProcessGoneDetail): Boolean { recreate(); return true }
    }

    /** What our own screen may ask for. Each answer goes back by its id (assets/net.js). */
    private inner class Bridge {
        private fun quote(x: Any) = JSONObject.quote(x.toString())

        @JavascriptInterface
        fun fetch(id: String, q: String) = net.fetch(JSONObject(q)) { js("netDone(${quote(id)}, $it)") }

        @JavascriptInterface
        fun scan(id: String, q: String) {
            val ports = JSONObject(q).getJSONArray("ports")
            net.scan(List(ports.length()) { ports.getInt(it) }) { js("netDone(${quote(id)}, $it)") }
        }

        @JavascriptInterface
        fun open(id: String, q: String) = net.stream(id, JSONObject(q), { line ->
            // If the screen is behind, it only gets the newest: an old level is no use to anyone.
            if (waiting.put(id, line) == null) runOnUiThread { waiting.remove(id)?.let { js("netLine(${quote(id)}, ${quote(it)})") } }
        }, { js("netEnd(${quote(id)}, $it)") })

        @JavascriptInterface
        fun close(id: String) = net.close(id)

        @JavascriptInterface
        fun guest(url: String, cookie: String, top: Int) = runOnUiThread {
            theirHost = Uri.parse(url).authority.orEmpty()
            CookieManager.getInstance().setCookie(url, "$cookie; Path=/") {
                theirs.layoutParams = FrameLayout.LayoutParams(-1, -1).apply { topMargin = top * ours.width / 1280 }
                theirs.loadUrl(url)
                theirs.visibility = View.VISIBLE
            }
        }

        @JavascriptInterface
        fun guestHide() = runOnUiThread {
            theirs.visibility = View.GONE
            theirs.loadUrl("about:blank")
        }

        @JavascriptInterface
        fun ucSurface(): Boolean {
            val all = packageManager.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
            val it = all.firstOrNull { a -> a.loadLabel(packageManager).toString().contains("UC Surface", true) } ?: return false
            startActivity(packageManager.getLaunchIntentForPackage(it.activityInfo.packageName) ?: return false)
            return true
        }
    }

    companion object {
        private const val HOME = "https://tablet.invalid/"
    }
}
