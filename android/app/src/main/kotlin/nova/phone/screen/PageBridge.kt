package nova.phone.screen

fun pageAddress(canonical: String): String? = canonical

fun typedAddress(typed: String): String? = typed

fun forBrowser(address: String): Boolean = true

class PageBridge(
    private val origin: String,
    private val known: () -> String?,
    private val add: (name: String, password: String, done: (Boolean) -> Unit) -> Unit,
    private val browse: (String) -> Unit,
) {
    fun take(text: String?, from: String, mainFrame: Boolean, reply: (String) -> Unit) {}

    fun belongsInside(url: String): Boolean = true
}
