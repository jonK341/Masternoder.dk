from django.shortcuts import render

from mn2_rpc.services import get_network_stats


def home(request):
    return render(request, "home.html", {"network_stats": get_network_stats()})
