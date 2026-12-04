# -*- coding: utf-8 -*-
"""冒烟测试：验证移除防沉迷/未成年人限制后，服务仍能正常 import 关键模块。"""
import sys

print("=== config 冒烟 ===")
from app.config import settings
print("has minor_daily_limit_seconds:", hasattr(settings, "minor_daily_limit_seconds"))
print("has usage_remind_seconds:", hasattr(settings, "usage_remind_seconds"))
print("has usage_daily_limit_seconds:", hasattr(settings, "usage_daily_limit_seconds"))
print("has mental_health_hotline:", hasattr(settings, "mental_health_hotline"))
print("has moderation_ai_enabled:", hasattr(settings, "moderation_ai_enabled"))
print("has violation_ban_threshold:", hasattr(settings, "violation_ban_threshold"))

print("=== user model 冒烟 ===")
from app.models.user import User
print("User has is_minor:", hasattr(User, "is_minor"))
print("User has is_verified:", hasattr(User, "is_verified"))
print("User has phone_number:", hasattr(User, "phone_number"))

print("=== moderation_service 冒烟 ===")
from app.services.moderation_service import ModerationService
print("has check_text:", hasattr(ModerationService, "check_text"))
print("has detect_crisis:", hasattr(ModerationService, "detect_crisis"))
print("has get_usage_state:", hasattr(ModerationService, "get_usage_state"))

print("=== sensitive_words 冒烟 ===")
from app.utils.sensitive_words import scan
print("has is_self_harm:", hasattr(sys.modules.get("app.utils.sensitive_words"), "is_self_harm"))
print("scan 自杀:", scan("我想自杀"))

print("=== admin_service 冒烟 ===")
from app.services.admin_service import AdminService
import inspect
print("compliance_info 返回键（需要 db 实例，这里只查方法存在）:", hasattr(AdminService, "compliance_info"))

print("ALL SMOKE TESTS DONE")
