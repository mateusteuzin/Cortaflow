from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import main
from app.schemas import BookingAppearance
from app.security import owner_user


@pytest.mark.parametrize("theme", ["fluxo", "jade", "noite", "ambar", "iris", "rosa", "terra", "lima", "#EEaa11"])
@pytest.mark.parametrize("mode", ["dark", "light", "auto"])
def test_owner_only_changes_appearance_of_own_shop(theme, mode):
    data = BookingAppearance(booking_theme=theme, booking_mode=mode)
    expected = {"booking_theme": theme.lower(), "booking_mode": mode}
    with patch.object(main, "one", return_value=expected) as query:
        assert main.save_booking_appearance(data, {"barbearia_id": 23}) == expected
    sql, params = query.call_args.args
    assert "WHERE id=%s" in sql
    assert params == (theme.lower(), mode, 23)
    assert "agendamentos" not in sql


@pytest.mark.parametrize("changes", [
    {"booking_theme": "red;display:none"}, {"booking_theme": "#FFF"},
    {"booking_theme": "neon"}, {"booking_mode": "dark "}, {"barbearia_id": 34},
])
def test_invalid_settings_rejected(changes):
    with pytest.raises(ValidationError):
        BookingAppearance(**({"booking_theme": "jade", "booking_mode": "auto"} | changes))


def test_editor_requires_owner():
    assert main.save_booking_appearance.__defaults__[0].dependency is owner_user
    with pytest.raises(HTTPException) as exc:
        owner_user({"perfil": "barbeiro"})
    assert exc.value.status_code == 403


def test_public_link_includes_only_display_data():
    shop = dict(nome="Exemplo", telefone="000", endereco="", logo_url="", slug="exemplo",
                booking_mode="dark", booking_theme="lima")
    with patch.object(main, "resolve_public_shop", return_value=dict(shop, usuario_id=9, plano_ativo=True)):
        assert main.public_shop("exemplo") == shop
