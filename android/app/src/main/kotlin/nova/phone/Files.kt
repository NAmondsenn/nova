package nova.phone

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/**
 * Writes [text] to [file], and leaves the old file or the new one, whole, should the phone die half
 * way through. Throws an [IOException] if it can't, with the old one left as it was.
 */
internal fun writeWhole(file: File, text: String) {
    val new = File("${file.path}.new")
    FileOutputStream(new).use {
        it.write(text.toByteArray())
        it.fd.sync()
    }
    Files.move(new.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE)
}
