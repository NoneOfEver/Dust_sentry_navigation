import sys
if sys.prefix == '/usr':
    sys.real_prefix = sys.prefix
    sys.prefix = sys.exec_prefix = '/home/sentry2070/DUST_Sentry_Navigation/install/sdformat_tools'
