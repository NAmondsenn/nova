package nova.phone.wake

import nova.phone.link.Message
import org.json.JSONObject
import java.io.File

class WakeFiles(private val folder: File, private val send: (String, Map<String, Any?>) -> Boolean) {
    val ready get() = false
    fun connected() {}
    fun wanted(files: JSONObject?) {}
    fun take(message: Message) {}
    fun load(): WakeWord? = null
}
