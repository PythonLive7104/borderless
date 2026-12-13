from django.contrib import admin

from .models import ContactMessage, Feedback


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ("email", "name", "company", "handled", "created_at")
    list_filter = ("handled", "created_at")
    search_fields = ("email", "name", "company", "message")
    readonly_fields = ("name", "email", "company", "message", "ip", "created_at")
    list_editable = ("handled",)


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("created_at", "category", "rating", "short_message", "page", "user", "handled")
    list_filter = ("handled", "category", "rating", "created_at")
    search_fields = ("message", "user__email", "page", "admin_note")
    readonly_fields = ("user", "organization", "category", "rating", "message", "page", "created_at")
    list_editable = ("handled",)

    @admin.display(description="Message")
    def short_message(self, obj):
        return (obj.message[:80] + "…") if len(obj.message) > 80 else obj.message
