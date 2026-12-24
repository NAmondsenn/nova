import java.util.Properties

plugins {
    id("com.android.application")
}

val number: String = Properties().apply { rootProject.file("app.properties").inputStream().use { load(it) } }.getProperty("number")

// What the app is signed with, which only the release job on GitHub has: a file with the key, and its
// password. Anywhere else there is neither, and assembleRelease makes an app without a signature.
val signingFile: String? = System.getenv("PHONE_KEY_FILE")
val signingPassword: String? = System.getenv("PHONE_KEY_PASSWORD")

android {
    namespace = "nova.phone"
    compileSdk = 36

    defaultConfig {
        applicationId = "nova.phone"
        minSdk = 35
        targetSdk = 36
        versionCode = number.toInt()
        versionName = number
        ndk { abiFilters += "arm64-v8a" }
    }

    if (signingFile != null && signingPassword != null) {
        signingConfigs.create("release") {
            storeFile = file(signingFile)
            storeType = "PKCS12"
            storePassword = signingPassword
            keyAlias = "nova-phone"
            // A file of this type has the one password, for itself and for the key in it.
            keyPassword = signingPassword
        }
    }
    buildTypes.named("release") { signingConfig = signingConfigs.findByName("release") }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // Nova's own sounds, from where the brain has them, so that there is one copy of each.
    sourceSets.getByName("main").assets.directories.add(rootProject.file("../sounds").path)

    // So that a test can look at what is put into the app.
    testOptions.unitTests.isIncludeAndroidResources = true
}

dependencies {
    testImplementation("junit:junit:4.13.2")
    // The tests run on a computer, where Android's own JSON is only an empty shell.
    testImplementation("org.json:json:20261213")
}

tasks.withType<Test>().configureEach {
    // What the phone and the brain say to each other, which the brain's own tests are held to too.
    val examples = rootProject.file("../tests/fixtures/protocol_examples.json")
    inputs.file(examples)
    systemProperty("protocol.examples", examples.path)
}
