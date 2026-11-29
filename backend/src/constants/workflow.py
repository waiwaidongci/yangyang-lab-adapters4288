from enum import StrEnum


class Role(StrEnum):
    ADMIN = 'admin'
    ANALYST = 'analyst'
    VIEWER = 'viewer'


class RunStatus(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'


class Decision(StrEnum):
    APPROVED = 'approved'
    REJECTED = 'rejected'


class TransferStatus(StrEnum):
    DRAFT = 'draft'          # 已开单，尚未批准；数量已预占
    APPROVED = 'approved'    # 负责人批准，可离线领货
    REJECTED = 'rejected'    # 退回，释放预占
    RECALLED = 'recalled'    # 留库跌破新上界，未结部分召回
    CLOSED = 'closed'        # 未领余量办结，预占释放


class ReceiptStatus(StrEnum):
    WRITTEN_OFF = 'written_off'        # 召回前领走，照常核销
    PENDING_RECOVERY = 'pending_recovery'  # 召回后领走，待追回
    RECOVERED = 'recovered'            # 追回件已签收入库
