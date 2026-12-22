"""登录与续期共用的 JWT 策略：空闲窗口可移动，首次登录的截止时间不可移动。"""
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken


class SessionRefreshToken(RefreshToken):
    @classmethod
    def for_user(cls, user):
        token = super().for_user(user)
        token["session_end"] = token["iat"] + int(settings.LOGIN_MAX_AGE.total_seconds())
        token["exp"] = min(token["exp"], token["session_end"])
        return token

    def verify(self):
        super().verify()
        # 不给旧版无截止时间的刷新令牌重新起算七天。
        self.check_exp("session_end")

    def set_exp(self, claim="exp", from_time=None, lifetime=None):
        super().set_exp(claim, from_time, lifetime)
        # 初始化时还没有 session_end；轮换时沿用签名中的原始值。
        if claim == "exp" and "session_end" in self.payload:
            self["exp"] = min(self["exp"], self["session_end"])

    @property
    def access_token(self):
        # SimpleJWT 先生成 access，再轮换 refresh，两个过期时间都要限制。
        access = super().access_token
        access["exp"] = min(access["exp"], self["session_end"])
        return access


class SessionRefreshSerializer(TokenRefreshSerializer):
    token_class = SessionRefreshToken

    def validate(self, attrs):
        try:
            return super().validate(attrs)
        except ObjectDoesNotExist as exc:
            raise TokenError("User no longer exists") from exc
