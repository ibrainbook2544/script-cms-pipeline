<?php
/**
 * Plugin Name: SEO Meta REST Bridge
 * Description: Registers Yoast SEO and Rank Math meta keys with show_in_rest=true
 *              so the obsidian-to-wp pipeline can write them via /wp-json/wp/v2/posts.
 *              Without this, the WP REST API silently drops writes to these keys.
 *
 * Install: drop this file into wp-content/mu-plugins/ on your WP site (create the
 * folder if it doesn't exist). No activation needed — must-use plugins load
 * automatically. Only required if WP_SEO_PLUGIN is set to yoast/rankmath/all.
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('init', function () {
    $auth_callback = function () {
        // Only authenticated users with edit_posts can write SEO meta.
        // The pipeline authenticates via Application Password as a user with this cap.
        return current_user_can('edit_posts');
    };

    $keys = [
        // Yoast SEO (https://yoast.com/wordpress/plugins/seo/)
        '_yoast_wpseo_title',
        '_yoast_wpseo_metadesc',
        '_yoast_wpseo_focuskw',

        // Rank Math (https://rankmath.com/)
        'rank_math_title',
        'rank_math_description',
        'rank_math_focus_keyword',
    ];

    foreach ($keys as $key) {
        register_post_meta('post', $key, [
            'type' => 'string',
            'single' => true,
            'show_in_rest' => true,
            'auth_callback' => $auth_callback,
        ]);
    }
});
