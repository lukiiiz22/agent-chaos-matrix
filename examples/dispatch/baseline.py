from dispatch import schedule


def agent(ctx, request):
    return schedule(ctx, request, reconcile=False)
