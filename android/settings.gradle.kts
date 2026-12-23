pluginManagement {
    repositories {
        google()
        // Google's copy of Maven Central first: Maven Central often answers GitHub's build machines with "429 Too Many Requests"
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        // Google's copy of Maven Central first: Maven Central often answers GitHub's build machines with "429 Too Many Requests"
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
    }
}
rootProject.name = "Digonto Mail"
include(":app")
