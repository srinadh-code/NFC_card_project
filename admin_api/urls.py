# Canonical, central Admin API surface — everything here lives under
# /api/admin/ (mounted in config/urls.py). This is the "new" home for admin
# logic; nfc_cards/urls.py and profiles/urls.py additionally expose two of
# these same view classes at their older paths for frontend backward
# compatibility (see the comments there).
from django.urls import path
from .cards.fulfilment import AdminAssignmentOrderListView, AdminOrderFulfilmentView, AdminCardProgrammingView

from .analytics.views import AdminAnalyticsSummaryView
from .announcements.views import (
    AdminAnnouncementDetailView,
    AdminAnnouncementListCreateView,
    AdminAnnouncementPublishView,
    AdminAnnouncementUnpublishView,
)
from .cards.views import (
    AdminCardActivateView,
    AdminCardAssignView,
    AdminCardAssignmentCustomerListView,
    AdminCardBlockView,
    AdminCardDetailView,
    AdminCardListCreateView,
    AdminCardMarkLostView,
)
from .customers.views import AdminCustomerDetailView, AdminCustomerListView
from .dashboard import AdminDashboardView
from .purchasers.views import AdminPurchaserDetailView, AdminPurchaserListView
from .orders.views import (
    AdminOrderAssignCardView,
    AdminOrderDetailView,
    AdminOrderListCreateView,
    AdminOrderStatusView,
)
from .profiles.views import (
    AdminProfileActivateView,
    AdminProfileDetailView,
    AdminProfileListCreateView,
    AdminProfileSuspendView,
)
from .profiles.review import AdminReviewGroupDetailView, AdminReviewGroupListView
from .reports.views import (
    AdminCustomerReportView,
    AdminOrderReportView,
    AdminReportHistoryView,
    AdminSalesReportView,
    AdminTapAnalyticsReportView,
)
from .support.views import (
    AdminSupportTicketDetailView,
    AdminSupportTicketListCreateView,
    AdminTicketMessageView,
    AdminTicketPriorityView,
    AdminTicketStatusView,
)
from .testimonials.views import (
    AdminTestimonialApproveView,
    AdminTestimonialDetailView,
    AdminTestimonialListView,
    AdminTestimonialMarkPendingView,
    AdminTestimonialRejectView,
    AdminTestimonialStatsView,
    AdminTestimonialToggleActiveView,
)
from .onboarding.views import AdminOnboardingListView, AdminOnboardingResendView
from .transactions.views import (
    AdminTransactionDetailView,
    AdminTransactionListCreateView,
    AdminTransactionSummaryView,
)

urlpatterns = [
    path("dashboard/", AdminDashboardView.as_view(), name="admin-dashboard"),
    # Paid purchasers are separate from the recipient/customer directory.
    path("purchasers/", AdminPurchaserListView.as_view(), name="admin-purchasers"),
    path("purchasers/<int:pk>/", AdminPurchaserDetailView.as_view(), name="admin-purchaser-detail"),
    # Customers
    path("customers/", AdminCustomerListView.as_view(), name="admin-customers"),
    path("customers/<int:pk>/", AdminCustomerDetailView.as_view(), name="admin-customer-detail"),
    # NFC Cards
    path("cards/", AdminCardListCreateView.as_view(), name="admin-cards"),
    path("cards/assignment-customers/", AdminCardAssignmentCustomerListView.as_view(), name="admin-card-assignment-customers"),
    path("cards/assignment-orders/", AdminAssignmentOrderListView.as_view(), name="admin-card-assignment-orders"),
    path("cards/<int:pk>/programming/", AdminCardProgrammingView.as_view(), name="admin-card-programming"),
    path("cards/<int:pk>/", AdminCardDetailView.as_view(), name="admin-card-detail"),
    path("cards/<int:pk>/assign/", AdminCardAssignView.as_view(), name="admin-card-assign"),
    path("cards/<int:pk>/activate/", AdminCardActivateView.as_view(), name="admin-card-activate"),
    path("cards/<int:pk>/block/", AdminCardBlockView.as_view(), name="admin-card-block"),
    path("cards/<int:pk>/mark-lost/", AdminCardMarkLostView.as_view(), name="admin-card-mark-lost"),
    # Profiles
    path("profiles/", AdminProfileListCreateView.as_view(), name="admin-profiles"),
    path("profiles/review-groups/", AdminReviewGroupListView.as_view(), name="admin-review-groups"),
    path("profiles/review-groups/<str:group_id>/", AdminReviewGroupDetailView.as_view(), name="admin-review-group-detail"),
    path("profiles/<int:pk>/", AdminProfileDetailView.as_view(), name="admin-profile-detail"),
    path("profiles/<int:pk>/activate/", AdminProfileActivateView.as_view(), name="admin-profile-activate"),
    path("profiles/<int:pk>/suspend/", AdminProfileSuspendView.as_view(), name="admin-profile-suspend"),
    # Orders
    path("orders/", AdminOrderListCreateView.as_view(), name="admin-orders"),
    path("orders/<int:pk>/", AdminOrderDetailView.as_view(), name="admin-order-detail"),
    path("orders/<int:pk>/status/", AdminOrderStatusView.as_view(), name="admin-order-status"),
    path("orders/<int:pk>/assign-card/", AdminOrderAssignCardView.as_view(), name="admin-order-assign-card"),
    path("orders/<int:pk>/fulfilment/", AdminOrderFulfilmentView.as_view(), name="admin-order-fulfilment"),
    # Transactions
    path("customer-onboarding/", AdminOnboardingListView.as_view(), name="admin-onboarding"),
    path("customer-onboarding/<int:pk>/resend/", AdminOnboardingResendView.as_view(), name="admin-onboarding-resend"),
    path("transactions/", AdminTransactionListCreateView.as_view(), name="admin-transactions"),
    path("transactions/summary/", AdminTransactionSummaryView.as_view(), name="admin-transaction-summary"),
    path("transactions/<int:pk>/", AdminTransactionDetailView.as_view(), name="admin-transaction-detail"),
    # Testimonials (customer-submitted, moderated here)
    path("testimonials/", AdminTestimonialListView.as_view(), name="admin-testimonials"),
    path("testimonials/stats/", AdminTestimonialStatsView.as_view(), name="admin-testimonial-stats"),
    path("testimonials/<int:pk>/", AdminTestimonialDetailView.as_view(), name="admin-testimonial-detail"),
    path(
        "testimonials/<int:pk>/approve/",
        AdminTestimonialApproveView.as_view(),
        name="admin-testimonial-approve",
    ),
    path("testimonials/<int:pk>/reject/", AdminTestimonialRejectView.as_view(), name="admin-testimonial-reject"),
    path(
        "testimonials/<int:pk>/pending/",
        AdminTestimonialMarkPendingView.as_view(),
        name="admin-testimonial-pending",
    ),
    path(
        "testimonials/<int:pk>/toggle-active/",
        AdminTestimonialToggleActiveView.as_view(),
        name="admin-testimonial-toggle-active",
    ),
    # Support
    path("support/", AdminSupportTicketListCreateView.as_view(), name="admin-support-tickets"),
    path("support/<int:pk>/", AdminSupportTicketDetailView.as_view(), name="admin-support-ticket-detail"),
    path("support/<int:pk>/status/", AdminTicketStatusView.as_view(), name="admin-support-ticket-status"),
    path("support/<int:pk>/priority/", AdminTicketPriorityView.as_view(), name="admin-support-ticket-priority"),
    path("support/<int:pk>/messages/", AdminTicketMessageView.as_view(), name="admin-support-ticket-messages"),
    # Announcements (System Messages)
    path("announcements/", AdminAnnouncementListCreateView.as_view(), name="admin-announcements"),
    path("announcements/<int:pk>/", AdminAnnouncementDetailView.as_view(), name="admin-announcement-detail"),
    path(
        "announcements/<int:pk>/publish/",
        AdminAnnouncementPublishView.as_view(),
        name="admin-announcement-publish",
    ),
    path(
        "announcements/<int:pk>/unpublish/",
        AdminAnnouncementUnpublishView.as_view(),
        name="admin-announcement-unpublish",
    ),
    # Analytics
    path("analytics/summary/", AdminAnalyticsSummaryView.as_view(), name="admin-analytics-summary"),
    # Reports
    path("reports/sales/", AdminSalesReportView.as_view(), name="admin-report-sales"),
    path("reports/tap-analytics/", AdminTapAnalyticsReportView.as_view(), name="admin-report-tap-analytics"),
    path("reports/customers/", AdminCustomerReportView.as_view(), name="admin-report-customers"),
    path("reports/orders/", AdminOrderReportView.as_view(), name="admin-report-orders"),
    path("reports/history/", AdminReportHistoryView.as_view(), name="admin-report-history"),
]
