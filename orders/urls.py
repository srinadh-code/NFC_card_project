from django.urls import path

from . import views

urlpatterns = [
    path("repeat-eligible/", views.RepeatPurchaseOrdersView.as_view(), name="repeat-purchase-orders"),
    path("repeat-consents/", views.RepeatPurchaseConsentView.as_view(), name="repeat-purchase-consents"),
    path("", views.CustomerOrderListCreateView.as_view(), name="my-orders"),
    path("track/", views.OrderTrackingByTokenView.as_view(), name="public-order-tracking"),
    path("<int:pk>/", views.CustomerOrderDetailView.as_view(), name="my-order-detail"),
    path("<int:pk>/cancel/", views.CustomerOrderCancelView.as_view(), name="my-order-cancel"),
]
