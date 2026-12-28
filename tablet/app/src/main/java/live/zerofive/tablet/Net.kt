package live.zerofive.tablet

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URL
import java.util.concurrent.Callable
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/** Talks to the band's programs on the home network, and to nothing else. */
class Net(context: Context) {
    private val pool = Executors.newCachedThreadPool()
    private val open = ConcurrentHashMap<String, HttpURLConnection>()
    private val shut = ConcurrentHashMap.newKeySet<String>()
    private val cm = context.getSystemService(ConnectivityManager::class.java)
    // Keeps the Wi-Fi awake between packets, so a fader doesn't lag. Android lets go of it when the app isn't in front.
    private val awake = context.getSystemService(WifiManager::class.java).createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "tablet")
    @Volatile private var home: Network? = null

    /** The band's router often has no internet, and then Android would rather send us nowhere, or over mobile data. */
    private val wifi = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) { home = network; cm.bindProcessToNetwork(network) }
        override fun onLost(network: Network) { if (home == network) { home = null; cm.bindProcessToNetwork(null) } }
    }

    init {
        System.setProperty("http.keepAlive", "false")  // a press sent down a connection that had died could go twice
        cm.registerNetworkCallback(NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET).removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(), wifi)
        awake.acquire()
    }

    fun stop() {
        cm.unregisterNetworkCallback(wifi)
        awake.release()
        for (id in open.keys) close(id)
        pool.shutdown()
    }

    /** Plain http to a home address, written as numbers, so a name can't lead it anywhere else. */
    private fun connect(q: JSONObject): HttpURLConnection {
        val url = URL(q.getString("url"))
        val numbers = Regex("""\d{1,3}(\.\d{1,3}){3}""").matches(url.host)
        val at = if (numbers) InetAddress.getByName(url.host) else null
        if (url.protocol != "http" || at == null || !(at.isSiteLocalAddress || at.isLinkLocalAddress)) throw IOException("not on the home network")
        val c = url.openConnection() as HttpURLConnection
        c.connectTimeout = 2000
        c.readTimeout = 5000
        c.instanceFollowRedirects = false
        c.useCaches = false
        q.optJSONObject("headers")?.let { h -> for (k in h.keys()) if (h.getString(k).isNotEmpty()) c.setRequestProperty(k, h.getString(k)) }
        return c
    }

    fun fetch(q: JSONObject, done: (JSONObject) -> Unit) = pool.execute {
        val out = JSONObject().put("status", 0).put("text", "")
        try {
            val c = connect(q)
            c.requestMethod = q.optString("method", "GET")
            if (q.has("body")) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                val body = q.getString("body").toByteArray()
                c.setFixedLengthStreamingMode(body.size)  // and never sent again by itself
                c.outputStream.use { it.write(body) }
            }
            val status = c.responseCode
            var text = (if (status < 400) c.inputStream else c.errorStream)?.use { it.readBytes().decodeToString() } ?: ""
            val pick = q.optJSONArray("pick")
            if (pick != null && status == 200) {  // DMX Suite's state is big: only what the screen shows goes on
                val all = JSONObject(text)
                val some = JSONObject()
                for (i in 0 until pick.length()) all.opt(pick.getString(i))?.let { some.put(pick.getString(i), it) }
                text = some.toString()
            }
            out.put("text", text).put("cookie", c.getHeaderField("Set-Cookie") ?: "").put("server", c.getHeaderField("Server") ?: "").put("status", status)
        } catch (_: Exception) {  // nothing answered, or not with anything of use
            out.put("status", 0)
        }
        done(out)
    }

    /** A program's live feed: `line` for each thing it says, `end` once, when it's over. */
    fun stream(id: String, q: JSONObject, line: (String) -> Unit, end: (Int) -> Unit) = pool.execute {
        var status = 0
        try {
            val c = connect(q)
            open[id] = c
            if (id in shut) c.disconnect()
            status = c.responseCode
            if (status == 200) c.inputStream.bufferedReader().useLines { all -> for (l in all) if (l.startsWith("data: ")) line(l.substring(6)) }
        } catch (_: Exception) {  // gone, or closed by us
        }
        open.remove(id)?.disconnect()
        if (!shut.remove(id)) end(if (status == 200) 0 else status)
    }

    fun close(id: String) {
        shut.add(id)
        pool.execute { open[id]?.disconnect() }  // it can block, so never on the screen's thread
    }

    /** Which addresses on this home network answer on these ports. Only the 254 nearest ours, however big the network is. */
    fun scan(ports: List<Int>, done: (JSONArray) -> Unit) = pool.execute {
        val found = JSONArray()
        val mine = cm.getLinkProperties(home ?: cm.activeNetwork)?.linkAddresses?.map { it.address }?.firstOrNull { it is Inet4Address && it.isSiteLocalAddress }
        if (mine != null) {
            val near = mine.hostAddress!!.substringBeforeLast('.')
            val lookers = Executors.newFixedThreadPool(64)
            val jobs = (1..254).flatMap { n -> ports.map { p -> Callable {
                try {
                    Socket().use { it.connect(InetSocketAddress("$near.$n", p), 400) }
                    "$near.$n:$p"
                } catch (_: IOException) { null }
            } } }
            for (a in lookers.invokeAll(jobs)) a.get()?.let { found.put(it) }
            lookers.shutdown()
        }
        done(found)
    }
}
