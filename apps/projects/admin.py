from django.contrib import admin

from .models import ActivityLog, Milestone, Project


class MilestoneInline(admin.TabularInline):
    model = Milestone
    extra = 0
    readonly_fields = ("status",)
    can_delete = False


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("title", "client", "freelancer", "status", "created_at")
    inlines = [MilestoneInline]

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Milestone)
class MilestoneAdmin(admin.ModelAdmin):
    list_display = ("title", "project", "amount", "status")
    list_filter = ("status",)
    readonly_fields = ("status",)  # status only changes through services

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ("milestone", "from_status", "to_status", "actor", "created_at")

    def has_change_permission(self, request, obj=None):
        return False
