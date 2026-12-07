from django.db import models


class FailedLogin(models.Model):

    class Method(models.TextChoices):
        PASSWORD = 'password', 'Password'
        TWO_FACTOR = 'two_factor', 'Two-factor'

    class View(models.TextChoices):
        ADMIN = 'admin', 'OSF admin'
        OSF = 'osf', 'OSF'

    created = models.DateTimeField(auto_now_add=True, db_index=True)
    method = models.CharField(max_length=255, choices=Method.choices)
    view = models.CharField(max_length=255, choices=View.choices)
    ip = models.GenericIPAddressField(null=True, blank=True)
    email = models.CharField(max_length=255, db_index=True)

    def __repr__(self):
        return f'<FailedLogin(id={self.id}, method={self.method}, view={self.view}, created={self.created})>'

    def __str__(self):
        return self.__repr__()
