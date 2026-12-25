"""Commun à tous les tests : aucun ne peut sortir sur internet."""
import socket

import pytest


@pytest.fixture(autouse=True)
def hors_ligne(monkeypatch):
    """Bloque toute connexion et toute résolution de nom, et garde la liste des tentatives."""
    tentatives = []

    def refuser(*a, **k):
        tentatives.append(a[1:] or a)
        raise OSError("réseau interdit pendant les tests")
    monkeypatch.setattr(socket.socket, "connect", refuser)
    monkeypatch.setattr(socket.socket, "connect_ex", refuser)
    monkeypatch.setattr(socket, "getaddrinfo", refuser)
    return tentatives
