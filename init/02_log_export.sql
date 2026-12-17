-- 新装在 01_seed_config.sql 后执行，存量库单独执行本文件。只注册按钮，不给角色自动授权。
INSERT INTO `dvadmin_system_menu_button`
 (`name`, `value`, `api`, `method`, `menu_id`, `create_datetime`, `update_datetime`, `name_en`, `name_zh_tw`)
SELECT '下载日志', 'logSearch:Export', '/api/log/es/{id}/export/', 1, src.menu_id, NOW(), NOW(), 'Download logs', '下載日誌'
FROM `dvadmin_system_menu_button` AS src
LEFT JOIN `dvadmin_system_menu_button` AS dst ON dst.value = 'logSearch:Export'
WHERE src.value = 'logSearch:Search' AND dst.value IS NULL;

SELECT `menu_id`, `name`, `value`, `api`, `method` FROM `dvadmin_system_menu_button`
WHERE `value` IN ('logSearch:Search', 'logSearch:Export');
