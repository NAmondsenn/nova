import java.util.Properties

plugins {
    id("com.android.application")
}

val number: String = Properties().apply { rootProject.file("app.properties").inputStream().use { load(it) } }.getProperty("number")

android {
    namespace = "nova.phone"
    compileSdk = 36

    defaultConfig {
        // What Android knows the app by, which is the Mac's id too: the namespace is only the code's own. Once
        // there is a release it can't change, as Android would take it for another app, beside the old one.
        applicationId = "io.github.namondsenn.nova"
        minSdk = 35
        targetSdk = 36
        versionCode = number.toInt()
        versionName = number
        ndk { abiFilters += "arm64-v8a" }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // Nova's own sounds, from where the brain has them, so that there is one copy of each.
    sourceSets.getByName("main").assets.directories.add(rootProject.file("../sounds").path)

    // So that a test can look at what is put into the app.
    testOptions.unitTests.isIncludeAndroidResources = true
}

// The tests run on GitHub's computer, which needs ONNX Runtime's build for computers. It has the same classes
// as the phone's, so only one of the two may be there.
configurations.matching { it.name.endsWith("UnitTestRuntimeClasspath") }.configureEach {
    exclude(group = "com.microsoft.onnxruntime", module = "onnxruntime-android")
}

dependencies {
    // For the settings page inside the app: with it a message from the page says which address and which frame
    // it is from, and only the address named hears of the app at all. Android's own way tells neither.
    implementation("androidx.webkit:webkit:1.18.0")
    // Runs the wake word's models. This is the newest which doesn't watch how it is used: from 1.29 on, the
    // builds for Android and Linux tell Microsoft of it, with the phone's own id, and the app has something
    // running for that from its start. So a newer one needs that seen to first.
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.28.0")
    testImplementation("com.microsoft.onnxruntime:onnxruntime:1.28.0")
    testImplementation("junit:junit:4.13.2")
    // The tests run on a computer, where Android's own JSON is only an empty shell.
    testImplementation("org.json:json:20261213")
    // And its views too. With this a test lays out the real ones, as a phone does.
    testImplementation("org.robolectric:robolectric:4.18.1")
}

tasks.withType<Test>().configureEach {
    // What the phone and the brain say to each other, which the brain's own tests are held to too.
    val examples = rootProject.file("../tests/fixtures/protocol_examples.json")
    inputs.file(examples)
    systemProperty("protocol.examples", examples.path)
    // openWakeWord's own models, which the workflow fetches and checks. None of them is in the app.
    systemProperty("models", rootProject.file("build/models").path)
    // Android's own code takes more than the half a gigabyte a test has by itself.
    maxHeapSize = "2g"
}
