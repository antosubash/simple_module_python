"""Frontend build steps shared by runtime and incremental development generation."""

# i18n can add imports to the page manifest; generate it before caching pages.
FRONTEND_BUILD_STEPS = ("deps", "i18n", "pages")
